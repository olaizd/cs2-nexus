#!/usr/bin/env python3
# FACEIT pro ladder demo bridge for CS2 NEXUS.
# Uses curl_cffi browser impersonation because api.faceit.com rejects plain Node fetch.
import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "vendor" / "py"))

try:
    from curl_cffi import requests
    import zstandard as zstd
except Exception as exc:  # surfaced to the Electron UI
    print(json.dumps({"type": "error", "message": f"Python 依赖不可用: {exc}"}, ensure_ascii=False), flush=True)
    raise SystemExit(1)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36 Edg/157.0.0.0"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Origin": "https://www.faceit.com",
    "Referer": "https://www.faceit.com/",
}
API = "https://api.faceit.com"
WEB = "https://www.faceit.com"
DATA_API = "https://open.faceit.com/data/v4"
DOWNLOAD_API = f"{API}/download/v2/demos/download"


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def fail(message):
    emit({"type": "error", "message": message})
    raise SystemExit(1)


def get(url, **kwargs):
    last = None
    for imp in ("edge101", "safari184", "chrome136"):
        try:
            r = requests.get(url, headers=HEADERS, impersonate=imp, timeout=45, **kwargs)
        except Exception as exc:
            last = str(exc)
            continue
        if r.status_code == 200:
            return r
        if r.status_code == 404:
            fail("未找到该 FACEIT 玩家或比赛")
        if r.status_code in (401, 403):
            fail("FACEIT 已限制匿名比赛数据（HTTP 403）；请在终端设置中保存 Data API Key 后重试。")
        last = f"HTTP {r.status_code}"
        if r.status_code not in (429, 503):
            break
    fail(f"FACEIT 数据节点无响应（{last or 'unknown'}）")


def get_json(url):
    r = get(url)
    try:
        return r.json()
    except Exception:
        fail("FACEIT 返回了无法解析的数据")


def data_key():
    return (os.environ.get("FACEIT_DATA_KEY") or "").strip()


def data_get(path):
    key = data_key()
    if not key:
        fail("未配置 FACEIT Data API Key；请在终端设置中保存 Server-side API Key 后重试。")
    headers = {**HEADERS, "Authorization": f"Bearer {key}"}
    try:
        r = requests.get(f"{DATA_API}{path}", headers=headers, impersonate="edge101", timeout=45)
    except Exception as exc:
        fail(f"FACEIT Data API 连接失败：{exc}")
    if r.status_code == 200:
        try:
            return r.json()
        except Exception:
            fail("FACEIT Data API 返回了无法解析的数据")
    if r.status_code == 404:
        fail("未找到该 FACEIT 玩家或比赛")
    detail = ""
    try:
        errors = r.json().get("errors") or []
        if errors and isinstance(errors[0], dict):
            detail = str(errors[0].get("message") or "")
    except Exception:
        pass
    if r.status_code in (400, 401, 403):
        suffix = f"：{detail}" if detail else ""
        fail(f"FACEIT Data API Key 无效或未授权（HTTP {r.status_code}）{suffix}；请重新生成 Server-side API Key。")
    if r.status_code == 429:
        fail("FACEIT Data API 请求过于频繁（HTTP 429）；请稍后再试。")
    fail(f"FACEIT Data API 请求失败（HTTP {r.status_code}）")


def post_json(url, payload, token):
    headers = {
        **HEADERS,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    try:
        r = requests.post(url, headers=headers, json=payload, impersonate="edge101", timeout=45)
    except Exception as exc:
        fail(f"FACEIT Downloads API 连接失败：{exc}")
    if r.status_code == 200:
        try:
            return r.json()
        except Exception:
            fail("FACEIT Downloads API 返回了无法解析的数据")
    detail = ""
    try:
        errors = r.json().get("errors") or []
        if errors and isinstance(errors[0], dict):
            detail = str(errors[0].get("message") or "")
    except Exception:
        pass
    if r.status_code in (401, 403):
        suffix = f"：{detail}" if detail else ""
        fail(f"FACEIT Downloads API 拒绝访问（HTTP {r.status_code}）{suffix}；请检查 Token 是否具有 Downloads API scope。")
    fail(f"FACEIT Downloads API 请求失败（HTTP {r.status_code}）")


def as_int(value, default=0):
    try:
        return int(float(value))
    except Exception:
        return default


def as_float(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def to_epoch_seconds(value):
    if value is None or value == "":
        return 0
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        try:
            n = int(float(text))
            return to_epoch_seconds(n)
        except Exception:
            pass
        try:
            from datetime import datetime, timezone
            return int(datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp())
        except Exception:
            return 0
    try:
        n = int(float(value))
    except Exception:
        return 0
    if n > 10**15:
        n //= 1000000
    elif n > 10**12:
        n //= 1000
    return n


def pick(mapping, *names):
    if not isinstance(mapping, dict):
        return ""
    for name in names:
        if name in mapping and mapping[name] not in (None, ""):
            return mapping[name]
    normalized = {str(k).strip().lower().replace(" ", "_"): v for k, v in mapping.items()}
    for name in names:
        key = str(name).strip().lower().replace(" ", "_")
        if key in normalized and normalized[key] not in (None, ""):
            return normalized[key]
    return ""


def as_percent(value):
    return as_int(str(value or "").replace("%", "").strip())


def fetch_official_history(user_id):
    data = data_get(f"/players/{quote(str(user_id), safe='')}/games/cs2/stats?limit=20&offset=0")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}
        if not stats:
            stats = item.get("match_stats") if isinstance(item.get("match_stats"), dict) else {}
        rounds = item.get("round_stats") if isinstance(item.get("round_stats"), dict) else {}
        match_id = str(pick(stats, "Match Id", "match_id") or pick(item, "match_id") or "").strip()
        if not match_id or match_id in seen:
            continue
        seen.add(match_id)
        result_raw = str(pick(stats, "Result", "result") or "").strip().lower()
        if result_raw in ("1", "win", "true", "won"):
            result = "win"
        elif result_raw in ("0", "loss", "false", "lost"):
            result = "loss"
        else:
            result = ""
        kills = as_int(pick(stats, "Kills", "kills"))
        deaths = as_int(pick(stats, "Deaths", "deaths"))
        assists = as_int(pick(stats, "Assists", "assists"))
        kd = as_float(pick(stats, "K/D Ratio", "K/D", "kd"))
        if not kd and deaths:
            kd = round(kills / deaths, 2)
        date = to_epoch_seconds(
            pick(stats, "Match Finished At", "Finished At", "finished_at")
            or pick(item, "finished_at", "date")
        )
        team = str(pick(stats, "Team", "team") or "")
        out.append({
            "matchId": match_id,
            "date": date,
            "map": str(pick(rounds, "Map", "map") or pick(stats, "Map", "map") or pick(item, "map") or ""),
            "score": str(pick(rounds, "Score", "score") or pick(stats, "Score", "score") or ""),
            "result": result,
            "team": team.replace("team_", ""),
            "kills": kills,
            "assists": assists,
            "deaths": deaths,
            "kd": kd,
            "adr": as_float(pick(stats, "ADR", "adr")),
            "hs": as_percent(pick(stats, "Headshots %", "Headshots%", "hs")),
            "elo": as_int(pick(stats, "Elo", "elo") or pick(item, "elo")),
            "eloDelta": as_int(pick(stats, "Elo Change", "elo_delta") or pick(item, "elo_delta")),
            "region": str(pick(stats, "Region", "region") or ""),
            "status": str(pick(stats, "Status", "status") or "FINISHED"),
        })
    out.sort(key=lambda x: x.get("date") or 0, reverse=True)
    return out[:20]


def fetch_history(user_id):
    key = data_key()
    if key:
        return fetch_official_history(user_id)
    url = f"{API}/stats/v1/stats/time/users/{quote(str(user_id), safe='')}/games/cs2?page=0&size=20"
    data = get_json(url)
    if not isinstance(data, list):
        return []
    out = []
    seen = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        match_id = str(item.get("matchId") or "").strip()
        if not match_id or match_id in seen:
            continue
        seen.add(match_id)
        win = str(item.get("i10", "")) == "1"
        loss = str(item.get("i10", "")) == "0"
        out.append({
            "matchId": match_id,
            "date": to_epoch_seconds(item.get("date") or item.get("created_at")),
            "map": str(item.get("i1") or ""),
            "score": str(item.get("i18") or ""),
            "result": "win" if win else ("loss" if loss else ""),
            "team": str(item.get("i5") or "").replace("team_", ""),
            "kills": as_int(item.get("i6")),
            "assists": as_int(item.get("i7")),
            "deaths": as_int(item.get("i8")),
            "kd": as_float(item.get("c2")),
            "adr": as_float(item.get("c10")),
            "hs": as_int(item.get("c4")),
            "elo": as_int(item.get("elo")),
            "eloDelta": as_int(item.get("elo_delta")),
            "region": str(item.get("i0") or ""),
            "status": str(item.get("status") or ""),
        })
    out.sort(key=lambda x: x.get("date") or 0, reverse=True)
    return out[:20]


def exact_player(nickname):
    """Resolve an exact FACEIT nickname; never accept a fuzzy/partial match."""
    payload = get_json(f"{WEB}/api/users/v1/nicknames/{quote(nickname, safe='')}")
    exact = payload.get("payload") if isinstance(payload, dict) else None
    if not isinstance(exact, dict) or not exact.get("id"):
        fail(f"未找到 FACEIT 玩家：{nickname}")
    resolved = str(exact.get("nickname") or "").strip()
    if resolved and resolved.casefold() != nickname.casefold():
        fail(f"FACEIT 昵称匹配异常：请求 {nickname}，返回 {resolved}")
    return exact, str(exact.get("id"))


def profile(nickname):
    nickname = (nickname or "").strip()
    if not nickname:
        fail("请输入 FACEIT 昵称")
    key = data_key()
    exact, player_id = exact_player(nickname)
    if key:
        loaded = data_get(f"/players/{quote(player_id, safe='')}")
        p = loaded if isinstance(loaded, dict) else None
        if not isinstance(p, dict):
            fail(f"未找到 FACEIT 玩家：{nickname}")
        resolved = str(p.get("nickname") or "").strip()
        if resolved and resolved.casefold() != nickname.casefold():
            fail(f"FACEIT 昵称匹配异常：请求 {nickname}，返回 {resolved}")
        # Some Data API responses omit games; retain the public exact profile's games.
        if not isinstance(p.get("games"), dict) and isinstance(exact.get("games"), dict):
            p = {**p, "games": exact.get("games")}
    else:
        p = exact
    games = p.get("games") if isinstance(p.get("games"), dict) else {}
    cs2 = games.get("cs2") if isinstance(games.get("cs2"), dict) else {}
    display_name = str(p.get("nickname") or nickname)
    prof = {
        "id": player_id,
        "nickname": display_name,
        "avatar": str(p.get("avatar") or ""),
        "country": str(p.get("country") or "").lower(),
        "elo": as_int(cs2.get("faceit_elo")),
        "level": as_int(cs2.get("skill_level")),
        "region": str(cs2.get("region") or ""),
        "steamId": str(cs2.get("game_player_id") or cs2.get("game_id") or ""),
        "steamName": str(cs2.get("game_player_name") or cs2.get("game_name") or ""),
        "profileUrl": str(p.get("faceit_url") or f"{WEB}/en/players/{quote(display_name, safe='')}").replace("{lang}", "en"),
    }
    matches = fetch_history(prof["id"])
    wins = sum(1 for m in matches if m.get("result") == "win")
    losses = sum(1 for m in matches if m.get("result") == "loss")
    kd_values = [m["kd"] for m in matches if m.get("kd")]
    adr_values = [m["adr"] for m in matches if m.get("adr")]
    stats = {
        "matches": len(matches),
        "wins": wins,
        "losses": losses,
        "avgKd": round(sum(kd_values) / len(kd_values), 2) if kd_values else 0,
        "avgAdr": round(sum(adr_values) / len(adr_values), 1) if adr_values else 0,
    }
    emit({"type": "result", "ok": True, "profile": prof, "stats": stats, "matches": matches})


def download(match_id, output):
    match_id = (match_id or "").strip()
    if not match_id:
        fail("缺少 FACEIT 比赛 ID")
    token = (os.environ.get("FACEIT_ACCESS_TOKEN") or "").strip()
    if not token:
        fail("未配置 FACEIT Downloads API Token；请先在终端设置中保存 Token。")
    payload = get_json(f"{API}/match/v2/match/{quote(match_id, safe='')}")
    p = payload.get("payload") if isinstance(payload, dict) else None
    if not isinstance(p, dict):
        fail("FACEIT 比赛详情为空")
    urls = [u for u in (p.get("demoURLs") or []) if isinstance(u, str) and u.startswith("http")]
    if not urls:
        fail("这场比赛没有可下载的 Demo（FACEIT 可能已清理旧对局）")
    resource_url = next((u for u in urls if ".zst" in u.lower()), urls[0])
    signed = post_json(DOWNLOAD_API, {"resource_url": resource_url}, token)
    signed_payload = signed.get("payload") if isinstance(signed, dict) else None
    url = str((signed_payload or {}).get("download_url") or "").strip()
    if not url.startswith("http"):
        fail("FACEIT Downloads API 未返回签名下载地址")
    dest = Path(output).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        if tmp.exists():
            tmp.unlink()
        try:
            r = requests.get(url, impersonate="edge101", timeout=45, stream=True)
        except Exception as exc:
            fail(f"Demo 签名地址下载失败：{exc}")
        if r.status_code != 200:
            try:
                r.close()
            except Exception:
                pass
            fail(f"Demo 签名地址下载失败（HTTP {r.status_code}）")
        total = as_int(r.headers.get("content-length"))
        received = 0
        last_emit = 0.0
        emit({"type": "progress", "phase": "download", "received": 0, "total": total, "percent": 0})
        try:
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(chunk_size=262144):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    received += len(chunk)
                    now = time.time()
                    if now - last_emit >= 0.35:
                        last_emit = now
                        pct = round(received / total * 100, 1) if total else 0
                        emit({"type": "progress", "phase": "download", "received": received, "total": total, "percent": pct})
        finally:
            try:
                r.close()
            except Exception:
                pass
        emit({"type": "progress", "phase": "extract", "received": received, "total": total, "percent": 100})
        with open(tmp, "rb") as src, open(dest, "wb") as dst:
            dctx = zstd.ZstdDecompressor()
            dctx.copy_stream(src, dst)
        try:
            tmp.unlink()
        except Exception:
            pass
        emit({"type": "result", "ok": True, "file": str(dest), "bytes": dest.stat().st_size, "source": "download-api"})
    except SystemExit:
        raise
    except Exception as exc:
        for f in (tmp, dest):
            try:
                if f.exists():
                    f.unlink()
            except Exception:
                pass
        fail(f"Demo 下载/解压失败：{exc}")


def decompress(input_path, output_path):
    src = Path(input_path).resolve()
    dest = Path(output_path).resolve()
    if not src.exists():
        fail("找不到选择的 Demo 压缩包")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(src, "rb") as fh, open(dest, "wb") as out:
            dctx = zstd.ZstdDecompressor()
            dctx.copy_stream(fh, out)
        emit({"type": "result", "ok": True, "file": str(dest), "bytes": dest.stat().st_size})
    except Exception as exc:
        try:
            if dest.exists():
                dest.unlink()
        except Exception:
            pass
        fail(f"Demo 解压失败：{exc}")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    p_profile = sub.add_parser("profile")
    p_profile.add_argument("--nickname", required=True)
    p_download = sub.add_parser("download")
    p_download.add_argument("--match-id", required=True)
    p_download.add_argument("--output", required=True)
    p_decompress = sub.add_parser("decompress")
    p_decompress.add_argument("--input", required=True)
    p_decompress.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.action == "profile":
        profile(args.nickname)
    elif args.action == "download":
        download(args.match_id, args.output)
    elif args.action == "decompress":
        decompress(args.input, args.output)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit({"type": "error", "message": f"FACEIT 链路异常：{exc}"})
        raise SystemExit(1)
