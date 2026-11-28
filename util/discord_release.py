"""Announce a release on Discord, for the shared "Publish Release" workflow.

Env: DISCORD_WEBHOOK, MOD_NAME, MOD_VERSION, MAJOR_VERSION, CURSEFORGE_URL, MODRINTH_URL,
MAVEN_PUBLISHED, and optional DISCORD_ROLE / DISCORD_MAJOR_ROLE (role IDs to ping; empty or
"none" = no ping). A link whose target was skipped is left out of the embed.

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


def find_icon(props, mc_version):
    override = (os.getenv("DISCORD_AVATAR") or "").strip()
    if override:
        return override
    group_path = props.get("mod_group_id", "").replace(".", "/")
    mod_info = get_json(f"https://maven.liukrast.net/{group_path}/{props.get('mod_id')}-{mc_version}/mod.json")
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

    cf_url = (os.getenv("CURSEFORGE_URL") or "").strip()
    modrinth_url = (os.getenv("MODRINTH_URL") or "").strip()
    maven_url = ""
    if os.getenv("MAVEN_PUBLISHED", "false").lower() == "true":
        group_path = props.get("mod_group_id", "").replace(".", "/")
        maven_url = f"https://maven.liukrast.net/{group_path}/{props.get('mod_id')}-{mc_version}/{version}"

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
    if cf_url:
        downloads.append(f"<:curseforge:1467573317970952332> [CurseForge]({cf_url})")
    if modrinth_url:
        downloads.append(f"<:modrinth:1467573288321548485> [Modrinth]({modrinth_url})")
    fields = []
    if downloads:
        fields.append({"name": "Download", "value": "\n".join(downloads), "inline": True})
    if maven_url:
        fields.append({
            "name": "Developer stuff",
            "value": f"<:maven:1467633150753505320> [Maven]({maven_url})",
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
    title_url = cf_url or modrinth_url or maven_url
    if title_url:
        embed["url"] = title_url

    payload = {"content": content_tag, "embeds": [embed]}
    username = webhook_name(name)
    if username:
        payload["username"] = username
    avatar = find_icon(props, mc_version)
    if avatar:
        payload["avatar_url"] = avatar

    response = requests.post(webhook, json=payload, timeout=15)
    if response.status_code not in (200, 204):
        sys.exit(f"Discord webhook failed: {response.status_code} {response.text}")
    print("Announced on Discord.")


if __name__ == "__main__":
    main()
