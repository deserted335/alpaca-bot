"""lei 저장 검색을 관리하고 주기적으로 갱신하는 작은 HTTP 서버입니다.

- 시작 후 LEI_FIRST_DELAY초 뒤부터 LEI_INTERVAL초마다 `lei up --all`을 실행합니다.
  자동 실행이 실패하거나 실패 후 다시 성공하면 GET /events로 알 수 있습니다.
- POST /up     : 지금 바로 `lei up --all`을 실행합니다.
- POST /add    : {"name", "query", "inbox", "threads"}로 검색을 등록하고 첫 메일을 받습니다.
- GET  /list   : 등록된 검색 목록을 돌려줍니다.
- POST /forget : {"name"} 검색을 지웁니다. Fastmail 폴더와 메일은 남습니다.

모든 lei 실행은 잠금 하나를 함께 써서 동시에 하나만 돕니다.
검색 결과는 LEI_IMAP_BASE/lore/<name> 폴더에 저장됩니다.
"""
import asyncio
import logging
import os
import re
import time
from collections import deque

from aiohttp import web

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("lei_server")

INTERVAL = int(os.getenv("LEI_INTERVAL", "1800"))
FIRST_DELAY = int(os.getenv("LEI_FIRST_DELAY", "300"))
TIMEOUT = int(os.getenv("LEI_TIMEOUT", "600"))
IMAP_BASE = os.getenv("LEI_IMAP_BASE", "").rstrip("/")
FOLDER_PREFIX = "lore/"
OUTPUT_LIMIT = 1500

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
INBOX_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
# 기간 조건이 없으면 lore 전체를 받을 수 있으므로 반드시 하나는 있어야 합니다.
RANGE_RE = re.compile(r"\b(rt|dt|d):\S")
MAX_QUERY = 500

lock = asyncio.Lock()
events: deque[dict] = deque(maxlen=50)
event_seq = 0
timer_failing = False


class BadRequest(Exception):
    pass


def output_for(name: str) -> str:
    return f"{IMAP_BASE}/{FOLDER_PREFIX}{name}"


def tail(text: str) -> str:
    # 진행률 줄("# https://... 123/?")은 길기만 하고 쓸모가 없어서 뺍니다.
    lines = [l for l in text.splitlines() if not re.fullmatch(r"#?\s*\S+ \d+/(\?|\d+)", l.strip())]
    return "\n".join(lines).strip()[-OUTPUT_LIMIT:]


async def lei(*args: str) -> tuple[int | None, str]:
    """lei를 실행하고 (종료 코드, 출력 끝부분)을 돌려줍니다. 시간 초과면 코드는 None입니다."""
    process = await asyncio.create_subprocess_exec(
        "lei", *args,
        stdin=asyncio.subprocess.DEVNULL,  # 비밀번호를 물으면 멈추지 말고 바로 실패하게 합니다.
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        return None, f"{TIMEOUT}초 안에 끝나지 않아 중단했습니다."
    return process.returncode, tail(stdout.decode(errors="replace"))


async def run_locked(source: str, *args: str) -> tuple[int | None, str]:
    async with lock:
        logger.info("lei %s start source=%s", args[0], source)
        code, output = await lei(*args)
        level = logging.INFO if code == 0 else logging.WARNING
        logger.log(level, "lei %s done source=%s code=%s\n%s", args[0], source, code, output)
        return code, output


def add_event(kind: str, code: int | None, output: str) -> None:
    global event_seq
    event_seq += 1
    events.append({"seq": event_seq, "kind": kind, "code": code, "output": output, "time": int(time.time())})


async def periodic() -> None:
    global timer_failing
    await asyncio.sleep(FIRST_DELAY)
    while True:
        if lock.locked():
            logger.info("lei is busy, skipping scheduled run")
        else:
            try:
                code, output = await run_locked("timer", "up", "--all")
            except OSError as err:
                code, output = -1, f"lei를 실행하지 못했습니다: {err}"
            if code != 0:
                add_event("timer_failed", code, output)
                timer_failing = True
            elif timer_failing:
                add_event("timer_recovered", code, output)
                timer_failing = False
        await asyncio.sleep(INTERVAL)


async def saved_searches() -> list[str]:
    code, output = await lei("ls-search")
    if code != 0:
        raise OSError(output)
    return [line.strip() for line in output.splitlines() if line.strip()]


def describe(action: str, code: int | None, output: str) -> tuple[dict, int]:
    if code is None:
        return {"ok": False, "message": f"⏱️ {action}: {output}"}, 504
    body = f"\n```\n{output}\n```" if output else ""
    if code == 0:
        return {"ok": True, "message": f"✅ {action} 완료{body}"}, 200
    return {"ok": False, "message": f"⚠️ {action} 실패 (종료 코드 {code}){body}"}, 200


def busy() -> web.Response:
    return web.json_response({"ok": False, "message": "lei가 다른 작업을 실행 중입니다. 잠시 후 다시 시도하세요."},
                             status=409)


async def read_json(request: web.Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        raise BadRequest("요청 형식이 올바르지 않습니다.") from None
    if not isinstance(data, dict):
        raise BadRequest("요청 형식이 올바르지 않습니다.")
    return data


def parse_name(data: dict) -> str:
    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise BadRequest("이름은 영문 소문자나 숫자로 시작하고, 소문자·숫자·`-`·`_`만 40자까지 쓸 수 있습니다.")
    return name


def parse_add(data: dict) -> tuple[str, str, str, bool]:
    name = parse_name(data)
    inbox = data.get("inbox") or "all"
    if not isinstance(inbox, str) or not INBOX_RE.fullmatch(inbox):
        raise BadRequest("인박스 이름이 올바르지 않습니다. 예: `all`, `linux-staging`, `dri-devel`")
    query = data.get("query")
    if not isinstance(query, str) or not query.strip():
        raise BadRequest("검색어를 입력하세요.")
    query = query.strip()
    if len(query) > MAX_QUERY or "\n" in query:
        raise BadRequest(f"검색어는 한 줄, {MAX_QUERY}자까지 쓸 수 있습니다.")
    if query.startswith("-"):
        raise BadRequest("`-`로 시작하는 검색어는 '그 단어가 없는 모든 메일'이 되므로 받지 않습니다.")
    if not RANGE_RE.search(query):
        raise BadRequest("기간 조건(`rt:2.weeks.ago..` 같은)을 넣어 주세요. 없으면 lore 전체를 받을 수 있습니다.")
    threads = data.get("threads", True)
    if not isinstance(threads, bool):
        raise BadRequest("threads 값이 올바르지 않습니다.")
    return name, inbox, query, threads


async def handle(request: web.Request, work, needs_lock: bool = True) -> web.Response:
    """잠금 확인과 공통 오류 처리를 한 곳에서 합니다. 목록 조회처럼 읽기만 하면 잠금을 보지 않습니다."""
    if needs_lock and lock.locked():
        return busy()
    try:
        return await work()
    except BadRequest as err:
        return web.json_response({"ok": False, "message": str(err)}, status=400)
    except OSError:
        logger.exception("lei failed to start")
        return web.json_response({"ok": False, "message": "lei를 실행하지 못했습니다. 서버 로그를 확인하세요."},
                                 status=500)


async def up(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        body, status = describe("`lei up --all`", *await run_locked("discord", "up", "--all"))
        return web.json_response(body, status=status)
    return await handle(request, work)


async def add(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        if not IMAP_BASE:
            raise BadRequest("서버에 LEI_IMAP_BASE가 설정되지 않았습니다.")
        name, inbox, query, threads = parse_add(await read_json(request))
        out = output_for(name)
        if out in await saved_searches():
            raise BadRequest(f"`{name}` 검색이 이미 있습니다. 먼저 /lei_forget으로 지우세요.")
        # -a(--augment)가 없으면 lei q는 출력 폴더의 기존 메일을 전부 지우고 시작합니다.
        args = ["q", "-a", "-I", f"https://lore.kernel.org/{inbox}", "-o", out]
        if threads:
            args.append("-t")
        args.append(query)
        body, status = describe(f"`{name}` 검색 등록", *await run_locked("discord", *args))
        return web.json_response(body, status=status)
    return await handle(request, work)


async def list_searches(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        prefix = f"{IMAP_BASE}/{FOLDER_PREFIX}" if IMAP_BASE else None
        names = []
        for search in await saved_searches():
            names.append(search[len(prefix):] if prefix and search.startswith(prefix) else search)
        if not names:
            return web.json_response({"ok": True, "message": "등록된 검색이 없습니다."})
        return web.json_response({"ok": True, "message": "📚 등록된 검색\n" + "\n".join(f"- `{n}`" for n in names)})
    return await handle(request, work, needs_lock=False)


async def forget(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        if not IMAP_BASE:
            raise BadRequest("서버에 LEI_IMAP_BASE가 설정되지 않았습니다.")
        name = parse_name(await read_json(request))
        out = output_for(name)
        if out not in await saved_searches():
            raise BadRequest(f"`{name}` 검색이 없습니다. /lei_list로 이름을 확인하세요.")
        body, status = describe(f"`{name}` 검색 삭제", *await run_locked("discord", "forget-search", out))
        if body["ok"]:
            body["message"] += "\nFastmail 폴더와 메일은 남아 있습니다. 필요 없으면 Fastmail에서 지우세요."
        return web.json_response(body, status=status)
    return await handle(request, work)


async def get_events(request: web.Request) -> web.Response:
    try:
        after = int(request.query.get("after", "0"))
    except ValueError:
        after = 0
    return web.json_response({"latest": event_seq, "events": [e for e in events if e["seq"] > after]})


async def start_background(app: web.Application) -> None:
    app["periodic"] = asyncio.create_task(periodic())


async def stop_background(app: web.Application) -> None:
    app["periodic"].cancel()


app = web.Application()
app.router.add_post("/up", up)
app.router.add_post("/add", add)
app.router.add_get("/list", list_searches)
app.router.add_post("/forget", forget)
app.router.add_get("/events", get_events)
app.on_startup.append(start_background)
app.on_cleanup.append(stop_background)

if __name__ == "__main__":
    web.run_app(app, host="0.0.0.0", port=8080)
