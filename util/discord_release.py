"""Announce a release on Discord, for the shared "Publish Release" workflow.

Env: DISCORD_WEBHOOK, MOD_NAME, MOD_VERSION, MAJOR_VERSION, CURSEFORGE_URL_<LOADER> and
MODRINTH_URL_<LOADER> (FABRIC, FORGE, NEOFORGE), MAVEN_ARTIFACTS (group/artifact/version, comma
separated, from maven_upload.py), and optional DISCORD_ROLE / DISCORD_MAJOR_ROLE (role IDs to ping; empty or
"none" = no ping). A link whose target was skipped is left out of the embed;
with more than one loader every link says which loader it is for.

The post shows the mod's name and icon instead of the webhook's own, so it looks the same whoever
set the webhook up: DISCORD_NAME / DISCORD_AVATAR override them. The icon is found like on the
maven site: mod.json "icon" on the maven, then liukrast.net/.../mod_icon/<id>.png, then Modrinth.
"""
import os
import sys
from datetime import datetime, timezone

import requests


def read_props():
    props = {}
    try:
        with open("gradle.properties", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "=" in line and not line.strip().startswith("#"):
                    key, val = line.strip().split("=", 1)
                    props[key.strip()] = val.strip()
    except FileNotFoundError:
        sys.exit("gradle.properties not found.")
    return props


def get_json(url):
    try:
        r = requests.get(url, timeout=5)
        if r.status_code == 200:
            return r.json()
    except (requests.RequestException, ValueError):
        pass
    return {}


def find_icon(props, mc_version, artifact_dirs=()):
    override = (os.getenv("DISCORD_AVATAR") or "").strip()
    if override:
        return override
    group_path = props.get("mod_group_id", "").replace(".", "/")
    # mod.json sits in the artifact folder: the published ones first, then <mod_id>-<minecraft_version>
    candidates = list(artifact_dirs) + [f"{group_path}/{props.get('mod_id')}-{mc_version}"]
    mod_info = {}
    for folder in candidates:
        mod_info = get_json(f"https://maven.liukrast.net/{folder}/mod.json")
        if mod_info:
            break
    if mod_info.get("icon"):
        return mod_info["icon"]
    mod_id = mod_info.get("id") or props.get("mod_id")
    if mod_id:
        url = f"https://liukrast.net/assets/liukrast/textures/mod_icon/{mod_id}.png"
        try:
            if requests.head(url, timeout=5).status_code == 200:
                return url
        except requests.RequestException:
            pass
    modrinth = mod_info.get("modrinth") or props.get("modrinth_id")
    if modrinth:
        return get_json(f"https://api.modrinth.com/v2/project/{modrinth}").get("icon_url") or ""
    return ""


def webhook_name(name):
    # Discord refuses webhook names over 80 characters or containing "discord"/"clyde"
    name = ((os.getenv("DISCORD_NAME") or "").strip() or name)[:80]
    return "" if not name or "discord" in name.lower() or "clyde" in name.lower() else name


LOADERS = (("fabric", "Fabric"), ("forge", "Forge"), ("neoforge", "NeoForge"))


def loader_links(platform):
    """[(label, url)] of one platform, one per published loader."""
    links = [(label, (os.getenv(f"{platform}_URL_{key.upper()}") or "").strip()) for key, label in LOADERS]
    return [(label, url) for label, url in links if url]


def maven_label(artifact):
    for key, label in LOADERS + (("common", "Common"),):
        if f"-{key}-" in f"-{artifact}-":
            return label
    return ""


def labelled(icon, title, links):
    """One line per link; the loader goes in brackets only when there is more than one."""
    if len(links) == 1:
        return [f"{icon} [{title}]({links[0][1]})"]
    return [f"{icon} [{title} ({label})]({url})" for label, url in links]


def role_mention(env_name):
    role = (os.getenv(env_name) or "").strip()
    return "" if not role or role.lower() == "none" else f"<@&{role}>"


def main():
    props = read_props()
    webhook = os.getenv("DISCORD_WEBHOOK")
    if not webhook:
        sys.exit("DISCORD_WEBHOOK is not set.")
    name = os.getenv("MOD_NAME") or props.get("mod_name", "")
    version = os.getenv("MOD_VERSION") or props.get("mod_version", "")
    mc_version = props.get("minecraft_version", "")
    is_major = os.getenv("MAJOR_VERSION", "false").lower() == "true"

    cf_links = loader_links("CURSEFORGE")
    modrinth_links = loader_links("MODRINTH")
    maven_links = []
    for path in [p.strip() for p in (os.getenv("MAVEN_ARTIFACTS") or "").split(",") if p.strip()]:
        artifact = path.rstrip("/").split("/")[-2] if path.count("/") >= 2 else path
        maven_links.append((maven_label(artifact) or artifact, f"https://maven.liukrast.net/{path}"))
    # In a multiloader project the common artifact is only for developers: keep it last
    maven_links.sort(key=lambda link: link[0] == "Common")

    # Roles to ping: only the ones the member set
    roles = [role_mention("DISCORD_ROLE")]
    if is_major:
        roles.append(role_mention("DISCORD_MAJOR_ROLE"))
    roles = [r for r in roles if r]
    content_tag = f"-# {' '.join(roles)}" if roles else ""

    changelog = ""
    if os.path.exists("changelog.md"):
        with open("changelog.md", "r", encoding="utf-8") as f:
            changelog = f.read()

    downloads = []
    if cf_links:
        downloads += labelled("<:curseforge:1467573317970952332>", "CurseForge", cf_links)
    if modrinth_links:
        downloads += labelled("<:modrinth:1467573288321548485>", "Modrinth", modrinth_links)
    fields = []
    if downloads:
        fields.append({"name": "Download", "value": "\n".join(downloads), "inline": True})
    if maven_links:
        fields.append({
            "name": "Developer stuff",
            "value": "\n".join(labelled("<:maven:1467633150753505320>", "Maven", maven_links)),
            "inline": True,
        })

    embed = {
        "title": f"{name} • v{version}",
        "color": 7049700,
        "description": (
            f"**Minecraft Version:** `{mc_version}`\n\n"
            f"<:clipboard:1483827195662303302> **Changelog:**\n"
            f"{changelog[:3000]}"
        ),
        "fields": fields,
        "footer": {"text": f"{name} • Automatic Release System"},
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    title_url = next((links[0][1] for links in (cf_links, modrinth_links, maven_links) if links), "")
    if title_url:
        embed["url"] = title_url

    payload = {"content": content_tag, "embeds": [embed]}
    username = webhook_name(name)
    if username:
        payload["username"] = username
    avatar = find_icon(props, mc_version, [url.split("maven.liukrast.net/", 1)[1].rsplit("/", 1)[0] for _, url in maven_links])
    if avatar:
        payload["avatar_url"] = avatar

    response = requests.post(webhook, json=payload, timeout=15)
    if response.status_code not in (200, 204):
        sys.exit(f"Discord webhook failed: {response.status_code} {response.text}")
    print("Announced on Discord.")


if __name__ == "__main__":
    main()
