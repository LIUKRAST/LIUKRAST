"""Reads gradle.properties and the project layout for the shared "Publish Release" workflow.

Writes step outputs to $GITHUB_OUTPUT (or prints them when it is not set):

    name, id, version, minecraft_version, curse_id, modrinth_id
    tag                the GitHub release tag: mod_version plus release_tag_suffix
    java_version       INPUT_JAVA (the workflow input) > java_version > guessed from minecraft_version
    loaders            the loaders to publish, space separated: fabric, forge and/or neoforge
    multi              true when the project has one subproject per loader (fabric/, forge/, neoforge/)
    game_versions      publish_game_versions (comma separated) or minecraft_version, one per line
    <loader>_files     the jars mc-publish uploads for that loader
    <loader>_version   the version number on CurseForge/Modrinth: mod_version, plus +<loader> when multi
    <loader>_name      the version title
    <loader>_dependencies  publish_dependencies_<loader>, else publish_dependencies, one per line

Options in gradle.properties:
    publish_loaders=fabric,neoforge     publish only these (default: every loader found)
    publish_game_versions=1.21,1.21.1   more Minecraft versions on CurseForge/Modrinth
    publish_dependencies_fabric=...     dependencies for one loader only
    release_tag_suffix=-1.20.1          added to the GitHub tag only, for a branch that releases the same
                                        mod_version as another branch (another Minecraft version)
"""
import os
import re
import sys

LOADERS = ("fabric", "forge", "neoforge")
LABELS = {"fabric": "Fabric", "forge": "Forge", "neoforge": "NeoForge"}
JAR_GLOB = "build/libs/!(*-@(dev|sources|javadoc|slim|all)).jar"


def read_props(path="gradle.properties"):
    props = {}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith(("#", "!")) or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                props[key.strip()] = value.strip()
    except FileNotFoundError:
        sys.exit("gradle.properties not found.")
    return props


def split_list(value):
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def guess_java(mc_version):
    """Java needed by a Minecraft version: 1.20.5+ is 21, 1.18-1.20.4 is 17, 26.x is 25."""
    m = re.match(r"^1\.(\d+)(?:\.(\d+))?", mc_version or "")
    if m:
        minor, patch = int(m.group(1)), int(m.group(2) or 0)
        if minor > 20 or (minor == 20 and patch >= 5):
            return "21"
        if minor >= 18:
            return "17"
        return "16" if minor == 17 else "8"
    if re.match(r"^\d+\.", mc_version or ""):
        return "25"  # year-based versions (26.1, ...)
    return "21"


def has_build_file(folder):
    return any(os.path.isfile(os.path.join(folder, name)) for name in ("build.gradle", "build.gradle.kts"))


def guess_single_loader():
    """For a one-loader project without mod_loader: look at the Gradle plugins."""
    text = ""
    for name in ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"):
        if os.path.isfile(name):
            with open(name, encoding="utf-8", errors="ignore") as f:
                text += f.read()
    if "net.neoforged" in text:
        return "neoforge"
    if "fabric-loom" in text:
        return "fabric"
    if "net.minecraftforge.gradle" in text or "ForgeGradle" in text:
        return "forge"
    return ""


def collect(props, input_java=""):
    out = {}
    name = props.get("mod_name", "")
    version = props.get("mod_version", "")
    mc_version = props.get("minecraft_version", "")
    out.update(
        name=name, id=props.get("mod_id", ""), version=version, tag=version + props.get("release_tag_suffix", ""),
        minecraft_version=mc_version,
        curse_id=props.get("curse_id", ""), modrinth_id=props.get("modrinth_id", ""),
    )
    out["java_version"] = (input_java or "").strip() or props.get("java_version", "") or guess_java(mc_version)

    found = [l for l in LOADERS if has_build_file(l)]
    multi = bool(found)
    if multi:
        loaders = found
    else:
        loader = props.get("mod_loader", "").strip().lower() or guess_single_loader()
        if loader not in LOADERS:
            sys.exit(f"Unknown loader '{loader}': set mod_loader to fabric, forge or neoforge in gradle.properties.")
        loaders = [loader]
    wanted = [l.lower() for l in split_list(props.get("publish_loaders"))]
    if wanted:
        unknown = [l for l in wanted if l not in loaders]
        if unknown:
            sys.exit(f"publish_loaders: {', '.join(unknown)} not found (this project has {', '.join(loaders)}).")
        loaders = [l for l in loaders if l in wanted]
    out["loaders"] = " ".join(loaders)
    out["multi"] = "true" if multi else "false"
    out["game_versions"] = "\n".join(split_list(props.get("publish_game_versions")) or [mc_version])

    for loader in loaders:
        prefix = f"{loader}/" if multi else ""
        out[f"{loader}_files"] = prefix + JAR_GLOB
        out[f"{loader}_version"] = f"{version}+{loader}" if multi else version
        out[f"{loader}_name"] = f"{name} [{version}]" + (f" {LABELS[loader]}" if multi else "")
        deps = props.get(f"publish_dependencies_{loader}") or props.get("publish_dependencies", "")
        out[f"{loader}_dependencies"] = "\n".join(split_list(deps))
    return out


def write_outputs(out):
    target = os.getenv("GITHUB_OUTPUT")
    lines = []
    for key, value in out.items():
        if "\n" in value:
            lines += [f"{key}<<EOF_{key}", value, f"EOF_{key}"]
        else:
            lines.append(f"{key}={value}")
    if target:
        with open(target, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    for key, value in out.items():
        print(f"{key}: {value}".replace("\n", ", "))


if __name__ == "__main__":
    write_outputs(collect(read_props(), os.getenv("INPUT_JAVA", "")))
