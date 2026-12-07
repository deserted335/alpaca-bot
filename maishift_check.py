"""maishift API를 터미널에서 확인하는 스크립트입니다. 표준 라이브러리만 사용합니다.

사용법 (API 키는 환경변수 MAISHIFT_API_KEY로 전달):

    python maishift_check.py versions                 # 1. 키 테스트 (1유닛)
    python maishift_check.py profile <핸들>           # 2. 프로필 조회 (5유닛)
    python maishift_check.py b50 <핸들>               # 3. B50 출력 (10유닛)
    python maishift_check.py notfound [핸들]          # 4-1. 404 확인 (5유닛)
    python maishift_check.py profile <비공개 핸들>    # 4-2. 403 확인 (5유닛)
    python maishift_check.py ratelimit <핸들>         # 4-3. 429 확인 (예산을 모두 씀)
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://maimai.shiftpsh.com"
USER_AGENT = "maishift-check/0.1"
TIMEOUT = 30


class MaishiftError(Exception):
    def __init__(self, status: int | None, code: str | None, message: str,
                 retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


def _int_or_none(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def error_from_http(err: urllib.error.HTTPError) -> MaishiftError:
    """HTTPError의 본문({"error": {"code", "message"}})과 Retry-After를 읽습니다."""
    code = None
    message = err.reason if isinstance(err.reason, str) else str(err.reason)
    try:
        body = json.loads(err.read().decode("utf-8"))
        error = body.get("error", {})
        code = error.get("code")
        message = error.get("message", message)
    except (ValueError, AttributeError, OSError):
        pass
    retry_after = _int_or_none(err.headers.get("Retry-After")) if err.headers else None
    return MaishiftError(err.code, code, message, retry_after)


def api_get(path: str, api_key: str, params: dict[str, str] | None = None) -> tuple[dict, dict]:
    """GET 요청을 보내 (JSON 본문, 레이트 리밋 헤더)를 돌려줍니다."""
    url = BASE_URL + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={
        "X-API-Key": api_key,
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    })
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = json.loads(response.read().decode("utf-8"))
            limits = {
                "limit": _int_or_none(response.headers.get("X-RateLimit-Limit")),
                "remaining": _int_or_none(response.headers.get("X-RateLimit-Remaining")),
            }
            return body, limits
    except urllib.error.HTTPError as err:
        raise error_from_http(err) from None
    except (urllib.error.URLError, TimeoutError) as err:
        raise MaishiftError(None, None, f"연결 실패: {getattr(err, 'reason', err)}") from None


def profile_path(handle: str, suffix: str = "") -> str:
    return f"/api/v1/profiles/{urllib.parse.quote(handle, safe='')}{suffix}"


def describe_error(err: MaishiftError, handle: str | None = None) -> str:
    """상태 코드와 에러 코드에 맞는 한국어 안내문을 만듭니다."""
    who = f"'{handle}'" if handle else "요청한 대상"
    if err.status is None:
        text = f"서버에 연결할 수 없습니다. ({err.message})"
    elif err.status == 404:
        text = f"{who} 핸들을 찾을 수 없습니다. 철자를 확인하세요."
    elif err.status == 403 and err.code == "not_public":
        text = f"{who} 프로필이 비공개라 조회할 수 없습니다."
    elif err.status == 403 and err.code == "app_suspended":
        text = "앱이 정지된 상태입니다. maishift 설정 › Developer를 확인하세요."
    elif err.status == 429:
        wait = f" {err.retry_after}초 뒤에" if err.retry_after is not None else " 잠시 뒤에"
        text = f"요청 한도를 초과했습니다.{wait} 다시 시도하세요."
    elif err.status == 401:
        text = "API 키가 없거나 올바르지 않습니다. MAISHIFT_API_KEY를 확인하세요."
    elif err.status == 400:
        text = "잘못된 요청입니다. 핸들이나 옵션 값을 확인하세요."
    elif err.status >= 500:
        text = "maishift 서버 오류입니다. 잠시 뒤에 다시 시도하세요."
    else:
        text = "알 수 없는 오류입니다."
    detail = f"HTTP {err.status}" if err.status is not None else "네트워크"
    if err.code:
        detail += f", {err.code}"
    if err.status is not None and err.message:
        detail += f": {err.message}"
    return f"{text} [{detail}]"


def format_limits(limits: dict) -> str:
    if limits.get("remaining") is None:
        return ""
    return f"(남은 한도: {limits['remaining']}/{limits.get('limit')})"


def format_versions(data: dict) -> str:
    versions = data.get("versions", [])
    latest = next((v for v in versions if v.get("id") == data.get("latestVersion")), None)
    latest_name = latest["name"] if latest else data.get("latestVersion")
    return f"키 정상: region={data.get('region')}, 버전 {len(versions)}개, 최신={latest_name}"


def format_profile(data: dict) -> str:
    profile = data.get("profile", {})
    return f"{profile.get('name')} (@{data.get('handle')}, {data.get('region')}) — 레이팅 {profile.get('rating')}"


def _format_record(rank: int, record: dict) -> str:
    achievement = record["achievement"] / 10000
    level = record["internalLevel"] / 10
    mark = "" if record.get("ratingAccurate", True) else " (추정 상수)"
    kind = "DX" if record["type"] == "DX" else "ST"
    return (f"{rank:>3}. {record['rating']:>4}  {achievement:>8.4f}%  "
            f"{level:>4.1f} {record['difficulty']:<9} {kind}  {record['title']}{mark}")


def format_b50(data: dict) -> str:
    """best.new/best.old의 chartId를 records와 매칭해 B50 목록 문자열을 만듭니다."""
    by_chart = {record["chartId"]: record for record in data.get("records", [])}
    best = data.get("best", {})
    lines = [f"@{data.get('handle')} ({data.get('region')}, 버전 {data.get('version')}, "
             f"동기화 {data.get('syncedAt')})"]
    total = 0
    for key, label in (("new", "신곡 B15"), ("old", "구곡 B35")):
        chart_ids = best.get(key, [])
        section_lines = []
        subtotal = 0
        for rank, chart_id in enumerate(chart_ids, start=1):
            record = by_chart.get(chart_id)
            if record is None:
                section_lines.append(f"{rank:>3}. (records에 없는 chartId {chart_id})")
                continue
            subtotal += record["rating"]
            section_lines.append(_format_record(rank, record))
        total += subtotal
        lines.append("")
        lines.append(f"[{label}] {len(chart_ids)}곡, 합계 {subtotal}")
        lines.extend(section_lines)
    lines.append("")
    lines.append(f"B50 합계: {total}")
    return "\n".join(lines)


def cmd_versions(args, api_key):
    data, limits = api_get("/api/v1/versions", api_key)
    print(format_versions(data), format_limits(limits))


def cmd_profile(args, api_key):
    data, limits = api_get(profile_path(args.handle), api_key)
    print(format_profile(data), format_limits(limits))


def cmd_b50(args, api_key):
    data, limits = api_get(profile_path(args.handle, "/records"), api_key)
    print(format_b50(data))
    print(format_limits(limits))


def cmd_notfound(args, api_key):
    data, _ = api_get(profile_path(args.handle), api_key)
    print(f"예상과 달리 프로필이 있습니다: {format_profile(data)}")


def cmd_ratelimit(args, api_key):
    """429가 나올 때까지 프로필(5유닛)을 반복 조회합니다. 앱 예산을 모두 소모합니다."""
    for attempt in range(1, args.max_requests + 1):
        try:
            _, limits = api_get(profile_path(args.handle), api_key)
        except MaishiftError as err:
            if err.status != 429:
                raise
            print(f"{attempt}번째 요청에서 429 발생.")
            raise
        print(f"{attempt}번째 요청 성공 {format_limits(limits)}")
        time.sleep(0.05)
    print(f"{args.max_requests}번 요청했지만 429가 나오지 않았습니다.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="maishift API 확인 도구")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("versions", help="키 테스트: /api/v1/versions (1유닛)").set_defaults(func=cmd_versions)
    p = sub.add_parser("profile", help="프로필 이름·레이팅 (5유닛)")
    p.add_argument("handle")
    p.set_defaults(func=cmd_profile)
    p = sub.add_parser("b50", help="B50 목록 (10유닛)")
    p.add_argument("handle")
    p.set_defaults(func=cmd_b50)
    p = sub.add_parser("notfound", help="없는 핸들로 404 확인 (5유닛)")
    p.add_argument("handle", nargs="?", default="nosuchhandlezzqx")
    p.set_defaults(func=cmd_notfound)
    p = sub.add_parser("ratelimit", help="429가 날 때까지 반복 조회 (앱 예산을 모두 씀)")
    p.add_argument("handle")
    p.add_argument("--max-requests", type=int, default=60)
    p.set_defaults(func=cmd_ratelimit)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    api_key = os.getenv("MAISHIFT_API_KEY", "").strip()
    if not api_key:
        print("MAISHIFT_API_KEY 환경변수를 설정하세요.", file=sys.stderr)
        return 2
    try:
        args.func(args, api_key)
    except MaishiftError as err:
        print(describe_error(err, getattr(args, "handle", None)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
