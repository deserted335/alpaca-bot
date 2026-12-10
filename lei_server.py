"""lore 검색(lei)과 Fastmail 배달(korgalore)을 관리하는 작은 HTTP 서버입니다.

lei가 lore에서 받으면서 바로 IMAP에 쓰면, 원거리 업로드가 느린 동안 lore 연결이 놀다가
끊겼습니다. 그래서 두 단계로 나눕니다.

  1. lei가 lore 검색 결과를 컨테이너 안의 v2 저장소(~/lei/<이름>)에 받습니다. (수십 초)
  2. korgalore(`kgl pull`)가 `lei up`을 돌리고, 새 메일을 Fastmail 폴더 <이름>에 JMAP으로 넣습니다.
     같은 Message-ID가 이미 그 폴더에 있으면 건너뜁니다.

검색 하나는 lei 저장 검색 하나와 korgalore 배달 설정 파일 하나(conf.d/<이름>.toml)입니다.
배달 설정 파일의 주석에 검색 조건을 함께 적어 두고, 목록을 보여 줄 때 씁니다.

- 시작 후 LEI_FIRST_DELAY초 뒤부터 LEI_INTERVAL초마다 `kgl pull`을 실행합니다.
  처음 실패하거나 실패 후 다시 성공하면 GET /events로 알 수 있습니다.
- POST /up     : 지금 바로 `kgl pull`을 실행합니다.
- POST /add    : {"name", "query", "inbox", "threads", "backfill"} 검색을 등록합니다.
                 Fastmail에 <이름> 폴더가 먼저 있어야 합니다.
- GET  /list   : 등록된 검색 목록을 돌려줍니다.
- POST /forget : {"name"} 검색과 배달 설정, 서버의 v2 저장소를 지웁니다. Fastmail 메일은 남습니다.

모든 lei/kgl 실행은 잠금 하나를 함께 써서 동시에 하나만 돕니다.
"""
import asyncio
import logging
import os
import re
import shutil
import time
from collections import deque
from pathlib import Path

from aiohttp import web

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("lei_server")

INTERVAL = int(os.getenv("LEI_INTERVAL", "1800"))
FIRST_DELAY = int(os.getenv("LEI_FIRST_DELAY", "300"))
QUERY_TIMEOUT = int(os.getenv("LEI_QUERY_TIMEOUT", "600"))
# JMAP 배달은 한 통에 0.7초쯤 걸려 처음 수천 통을 넣으면 30분을 넘길 수 있습니다.
PULL_TIMEOUT = int(os.getenv("LEI_PULL_TIMEOUT", "3600"))
KGL_TARGET = os.getenv("LEI_KGL_TARGET", "fastmail")
LEI_DIR = Path.home() / "lei"
CONF_D = Path.home() / ".config" / "korgalore" / "conf.d"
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


class StepFailed(Exception):
    """lei나 kgl 단계 하나가 실패했습니다. 메시지에 단계 이름과 출력 끝부분이 들어 있습니다."""


def tail(text: str) -> str:
    # 진행률 줄("# https://... 123/?", 진행 막대)은 길기만 하고 쓸모가 없어서 뺍니다.
    lines = []
    for line in text.replace("\r", "\n").splitlines():
        stripped = line.strip()
        if not stripped or re.fullmatch(r"#?\s*\S+ \d+/(\?|\d+)", stripped) or "[#" in stripped:
            continue
        lines.append(stripped)
    return "\n".join(lines)[-OUTPUT_LIMIT:]


async def run(*args: str, timeout: int) -> tuple[int | None, str]:
    """명령을 실행하고 (종료 코드, 출력 끝부분)을 돌려줍니다. 시간 초과면 코드는 None입니다."""
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,  # 무언가를 물으면 멈추지 말고 바로 실패하게 합니다.
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        return None, f"{timeout}초 안에 끝나지 않아 중단했습니다."
    return process.returncode, tail(stdout.decode(errors="replace"))


async def step(label: str, *args: str, timeout: int) -> str:
    logger.info("%s start: %s", label, " ".join(args[:3]))
    code, output = await run(*args, timeout=timeout)
    if code != 0:
        logger.warning("%s failed code=%s\n%s", label, code, output)
        raise StepFailed(f"{label} 실패 (종료 코드 {code})" + (f"\n```\n{output}\n```" if output else ""))
    logger.info("%s done\n%s", label, output)
    return output


def kgl_pull(*extra: str) -> list[str]:
    return ["kgl", "-v", "INFO", "pull", *extra]


def summarize_pull(output: str) -> str:
    """kgl pull 출력에서 결과 줄만 고릅니다."""
    keep = [l for l in output.splitlines()
            if re.search(r"(?i)deliver|pull complete|new message|fail|error|warn", l)
            and not l.startswith("Delivering to")]
    return "\n".join(keep[-8:]) or output[-300:] or "(출력 없음)"


# ---- 자동 갱신 ---------------------------------------------------------------

def add_event(kind: str, output: str) -> None:
    global event_seq
    event_seq += 1
    events.append({"seq": event_seq, "kind": kind, "output": output, "time": int(time.time())})


async def periodic() -> None:
    global timer_failing
    await asyncio.sleep(FIRST_DELAY)
    while True:
        if lock.locked():
            logger.info("busy, skipping scheduled pull")
        else:
            error = None
            try:
                async with lock:
                    # 검색 하나가 lore에서 실패해도 나머지 배달은 돌고, 끝에 종료 코드 3으로 알립니다.
                    await step("kgl pull", *kgl_pull("--fail-on-feed-error"), timeout=PULL_TIMEOUT)
            except StepFailed as err:
                error = str(err)
            except Exception as err:  # 자동 갱신 루프가 죽지 않게 합니다.
                logger.exception("scheduled pull crashed")
                error = f"자동 갱신 중 오류: {err}"
            if error:
                # 실패가 이어지는 동안에는 처음 한 번만 알립니다.
                if not timer_failing:
                    add_event("timer_failed", error[-OUTPUT_LIMIT:])
                timer_failing = True
            elif timer_failing:
                add_event("timer_recovered", "")
                timer_failing = False
        await asyncio.sleep(INTERVAL)


# ---- 검색 파일 ---------------------------------------------------------------

def conf_path(name: str) -> Path:
    return CONF_D / f"{name}.toml"


def toml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_delivery(name: str, inbox: str, query: str, threads: bool) -> None:
    CONF_D.mkdir(parents=True, exist_ok=True)
    text = (f"# lei_server가 만든 파일입니다. /lei_forget으로 지우세요.\n"
            f"# inbox: {inbox}\n# threads: {'yes' if threads else 'no'}\n# query: {query}\n"
            f"[deliveries.{name}]\n"
            f"feed = {toml_str('lei:' + str(LEI_DIR / name))}\n"
            f"target = {toml_str(KGL_TARGET)}\n"
            f"labels = [{toml_str(name)}]\n")
    conf_path(name).write_text(text, encoding="utf-8")


def read_delivery_meta(path: Path) -> dict[str, str]:
    meta = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"#\s*(inbox|threads|query):\s*(.*)", line)
        if match:
            meta[match.group(1)] = match.group(2)
    return meta


async def fastmail_folders() -> set[str]:
    output = await step("Fastmail 폴더 목록", "kgl", "labels", KGL_TARGET, timeout=120)
    return {m.group(1).strip().lower() for m in re.finditer(r"(?m)^\s*-\s+(.+)$", output)}


def start_from_first_message(name: str) -> bool:
    """배달 시작점을 저장소의 첫 메일로 옮겨, 이미 받은 메일도 다음 pull에서 배달되게 합니다.

    korgalore는 새 배달을 '지금 이후'부터 시작하므로 처음 받은 메일은 그대로 두면 배달되지 않습니다.
    """
    from korgalore.lei_feed import LeiFeed  # korgalore는 이 컨테이너에만 설치돼 있습니다.

    feed = LeiFeed(name, f"lei:{LEI_DIR / name}")
    epoch = feed.get_highest_epoch()
    first = feed.get_first_commit(epoch)
    if not first:
        return False
    feed.save_delivery_info(name, epoch=epoch, latest_commit=first)
    return True


# ---- HTTP -------------------------------------------------------------------

def reply(ok: bool, message: str, status: int = 200) -> web.Response:
    return web.json_response({"ok": ok, "message": message[:1900]}, status=status)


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


def parse_bool(data: dict, key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise BadRequest(f"{key} 값이 올바르지 않습니다.")
    return value


def parse_add(data: dict) -> tuple[str, str, str, bool, bool]:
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
    return name, inbox, query, parse_bool(data, "threads", True), parse_bool(data, "backfill", True)


async def handle(work, needs_lock: bool = True) -> web.Response:
    """잠금 확인과 공통 오류 처리를 한 곳에서 합니다. 목록 조회처럼 읽기만 하면 잠금을 보지 않습니다."""
    if needs_lock and lock.locked():
        return reply(False, "lei가 다른 작업을 실행 중입니다. 잠시 후 다시 시도하세요.", 409)
    try:
        if not needs_lock:
            return await work()
        async with lock:
            return await work()
    except BadRequest as err:
        return reply(False, str(err), 400)
    except StepFailed as err:
        return reply(False, f"⚠️ {err}")
    except OSError:
        logger.exception("command failed to start")
        return reply(False, "lei나 kgl을 실행하지 못했습니다. 서버 로그를 확인하세요.", 500)


async def up(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        output = await step("kgl pull", *kgl_pull("--fail-on-feed-error"), timeout=PULL_TIMEOUT)
        return reply(True, f"✅ `kgl pull` 완료\n```\n{summarize_pull(output)}\n```")
    return await handle(work)


async def add(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        name, inbox, query, threads, backfill = parse_add(await read_json(request))
        if conf_path(name).exists() or (LEI_DIR / name).exists():
            raise BadRequest(f"`{name}` 검색이 이미 있습니다. 먼저 /lei_forget으로 지우세요.")
        if name not in await fastmail_folders():
            raise BadRequest(f"Fastmail에 `{name}` 폴더가 없습니다. 먼저 만들어 주세요. "
                             "폴더는 위치와 상관없이 마지막 이름으로 찾으므로, 같은 이름의 폴더가 둘이면 안 됩니다.")
        LEI_DIR.mkdir(parents=True, exist_ok=True)
        args = ["lei", "q", "-I", f"https://lore.kernel.org/{inbox}", f"--output=v2:{LEI_DIR / name}"]
        if threads:
            args.append("-t")
        fetched = await step("lore에서 받기", *args, query, timeout=QUERY_TIMEOUT)
        written = re.search(r"(\d+) written", fetched)
        write_delivery(name, inbox, query, threads)
        lines = [f"✅ `{name}` 등록 완료: lore에서 {written.group(1) if written else '?'}통 받음"]
        # 첫 pull은 korgalore가 검색 상태를 만드는 단계라 배달하지 않으므로 --force로 한 번 더 돌립니다.
        await step("kgl pull (준비)", *kgl_pull(name), timeout=PULL_TIMEOUT)
        if backfill and await asyncio.to_thread(start_from_first_message, name):
            output = await step("Fastmail에 넣기", *kgl_pull("--force", "--no-update", name),
                                timeout=PULL_TIMEOUT)
            lines.append(f"```\n{summarize_pull(output)}\n```")
        else:
            lines.append("이미 받은 메일은 넣지 않고, 다음 갱신부터 새 메일만 Fastmail에 넣습니다.")
        return reply(True, "\n".join(lines))
    return await handle(work)


async def list_searches(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        paths = sorted(CONF_D.glob("*.toml")) if CONF_D.exists() else []
        if not paths:
            return reply(True, "등록된 검색이 없습니다.")
        lines = ["📚 등록된 검색"]
        for path in paths:
            meta = read_delivery_meta(path)
            detail = f"{meta.get('inbox', '?')}, 스레드 {'켜짐' if meta.get('threads') == 'yes' else '꺼짐'}"
            lines.append(f"• `{path.stem}` ({detail})" + (f"\n  `{meta['query']}`" if "query" in meta else ""))
        return reply(True, "\n".join(lines))
    return await handle(work, needs_lock=False)


async def forget(request: web.Request) -> web.Response:
    async def work() -> web.Response:
        name = parse_name(await read_json(request))
        if not conf_path(name).exists() and not (LEI_DIR / name).exists():
            raise BadRequest(f"`{name}` 검색이 없습니다. /lei_list로 이름을 확인하세요.")
        conf_path(name).unlink(missing_ok=True)
        if (LEI_DIR / name).exists():
            await run("lei", "forget-search", str(LEI_DIR / name), timeout=120)
            shutil.rmtree(LEI_DIR / name, ignore_errors=True)
        return reply(True, f"✅ `{name}` 검색을 지웠습니다. Fastmail 폴더와 메일은 남아 있습니다.")
    return await handle(work)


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
