import hashlib
import json
import io
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
import paramiko

host = os.getenv('SSH_HOST')
user = os.getenv('SSH_USER') or 'liukrast'
private_key = os.getenv('SSH_KEY')  # password login is disabled on the server

METADATA_FILE = "maven-metadata.xml"
CHECKSUMS = ("md5", "sha1", "sha256", "sha512")


local_repo_root = "repo"
remote_maven_root = "/var/www/maven"


def load_private_key(text):
    for key_class in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return key_class.from_private_key(io.StringIO(text))
        except paramiko.SSHException:
            continue
    sys.exit("SSH_KEY is not a supported private key.")


def connect():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, username=user, pkey=load_private_key(private_key), look_for_keys=False, allow_agent=False)
    return client


def version_key(version):
    return [(0, int(part)) if part.isdigit() else (-1, part) for part in re.split(r"[.\-+]", version)]


def read_versions(xml_bytes):
    if not xml_bytes:
        return []
    root = ET.fromstring(xml_bytes)
    return [node.text for node in root.findall("./versioning/versions/version") if node.text]


def build_metadata(group, artifact, versions):
    newest = versions[-1]
    root = ET.Element("metadata")
    ET.SubElement(root, "groupId").text = group
    ET.SubElement(root, "artifactId").text = artifact
    versioning = ET.SubElement(root, "versioning")
    ET.SubElement(versioning, "latest").text = newest
    ET.SubElement(versioning, "release").text = newest
    versions_node = ET.SubElement(versioning, "versions")
    for version in versions:
        ET.SubElement(versions_node, "version").text = version
    ET.SubElement(versioning, "lastUpdated").text = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8") + b"\n"


def read_remote(sftp, path):
    try:
        with sftp.open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_remote(sftp, path, data):
    with sftp.open(path, "wb") as f:
        f.write(data)
    for algorithm in CHECKSUMS:
        with sftp.open(f"{path}.{algorithm}", "w") as f:
            f.write(hashlib.new(algorithm, data).hexdigest())


def find_artifacts(group_path, version):
    """Every artifact of this release: repo/<group>/<artifact>/<version>/ (one per loader in a multiloader project)."""
    base = os.path.join(local_repo_root, group_path)
    if not os.path.isdir(base):
        return []
    return sorted(a for a in os.listdir(base) if os.path.isdir(os.path.join(base, a, version)))


def other_groups(version):
    """Where Gradle published instead, to explain a wrong group."""
    found = []
    for root, dirs, _ in os.walk(local_repo_root):
        if version in dirs:
            found.append(os.path.relpath(os.path.dirname(root), local_repo_root).replace("\\", "/"))
    return sorted(set(found))


def ensure_remote_dir(sftp, path):
    current = ""
    for folder in path.strip("/").split("/"):
        current = f"/{folder}" if not current else f"{current}/{folder}"
        try:
            sftp.stat(current)
        except FileNotFoundError:
            sftp.mkdir(current)


def merge_metadata(sftp, local_artifact_dir, remote_artifact_dir, group, artifact, version):
    local_path = os.path.join(local_artifact_dir, METADATA_FILE)
    local_versions = [version]
    if os.path.isfile(local_path):
        with open(local_path, "rb") as f:
            local_versions = read_versions(f.read()) or [version]
    remote_versions = read_versions(read_remote(sftp, f"{remote_artifact_dir}/{METADATA_FILE}"))
    versions = sorted(set(remote_versions) | set(local_versions), key=version_key)
    write_remote(sftp, f"{remote_artifact_dir}/{METADATA_FILE}", build_metadata(group, artifact, versions))
    print(f"{artifact}: {METADATA_FILE} merged, {len(remote_versions)} remote + {len(local_versions)} local -> {len(versions)} versions")


def write_release_info(sftp, remote_artifact_dir, props, version):
    """release.json next to maven-metadata.xml: lets mod-stats on the VPS find this mod on CurseForge/Modrinth."""
    info = {
        "mod_id": props.get("mod_id", ""), "name": props.get("mod_name", ""),
        "curse_id": props.get("curse_id", ""), "modrinth_id": props.get("modrinth_id", ""),
        "minecraft_version": props.get("minecraft_version", ""), "version": version,
        "date": time.strftime("%Y-%m-%d", time.gmtime()),
    }
    with sftp.open(f"{remote_artifact_dir}/release.json", "w") as f:
        f.write(json.dumps(info, indent=2) + "\n")


def set_output(name, value):
    target = os.getenv("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def main():
    if not host or not private_key:
        sys.exit("Missing required environment variables: SSH_HOST and SSH_KEY.")

    props = {}
    try:
        with open("gradle.properties", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "=" in line and not line.strip().startswith("#"):
                    key, val = line.strip().split("=", 1)
                    props[key.strip()] = val.strip()
    except FileNotFoundError:
        sys.exit("gradle.properties not found.")

    group_id = props.get("mod_group_id", "")
    version = props.get("mod_version", "")
    if not group_id or not version:
        sys.exit("gradle.properties needs mod_group_id and mod_version.")
    group_path = group_id.replace(".", "/")

    artifacts = find_artifacts(group_path, version)
    if not artifacts:
        elsewhere = other_groups(version)
        hint = f" Gradle published it under {', '.join(elsewhere)}: set group = mod_group_id in the build." if elsewhere else \
            " Check that the build publishes to the repo/ folder of the project (see the README, point 4.2)."
        sys.exit(f"No artifact of version {version} found in {local_repo_root}/{group_path}.{hint}")

    ssh = connect()
    sftp = ssh.open_sftp()
    published = []
    for artifact in artifacts:
        relative_version_dir = f"{group_path}/{artifact}/{version}"
        local_version_dir = os.path.join(local_repo_root, group_path, artifact, version)
        for root, _, files in os.walk(local_version_dir):
            for file in files:
                local_file = os.path.join(root, file)
                relative = os.path.relpath(local_file, local_repo_root).replace("\\", "/")
                remote_file = f"{remote_maven_root}/{relative}"
                ensure_remote_dir(sftp, os.path.dirname(remote_file))
                sftp.put(local_file, remote_file)
                print(f"Uploaded: {relative}")
        merge_metadata(sftp, os.path.join(local_repo_root, group_path, artifact),
                       f"{remote_maven_root}/{group_path}/{artifact}", group_id, artifact, version)
        write_release_info(sftp, f"{remote_maven_root}/{group_path}/{artifact}", props, version)
        published.append(relative_version_dir)
    sftp.close()

    _, stdout, stderr = ssh.exec_command("/usr/local/bin/maven-reload")
    print(stdout.read().decode().strip())
    print(stderr.read().decode().strip())
    if stdout.channel.recv_exit_status() != 0:
        print("Maven frontend reload failed, run maven-reload on the server.")
    ssh.close()

    # For the Discord announcement: group/artifact/version of everything uploaded
    set_output("artifacts", ",".join(published))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.exit(f"Error: {e}")
