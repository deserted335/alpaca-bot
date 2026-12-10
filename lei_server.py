"""lei 저장 검색을 주기적으로 갱신하고, 봇이 요청하면 즉시 갱신하는 작은 HTTP 서버입니다.

- 시작 후 LEI_FIRST_DELAY초 뒤부터 LEI_INTERVAL초마다 `lei up --all`을 실행합니다.
  (호스트의 systemd 타이머를 대신합니다.)
- POST /up : 지금 바로 `lei up --all`을 실행하고 결과를 JSON으로 돌려줍니다.
"""
import asyncio
import logging
import os

from aiohttp import web

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("lei_server")

INTERVAL = int(os.getenv("LEI_INTERVAL", "1800"))
FIRST_DELAY = int(os.getenv("LEI_FIRST_DELAY", "300"))
TIMEOUT = int(os.getenv("LEI_TIMEOUT", "600"))
OUTPUT_LIMIT = 1500

lock = asyncio.Lock()


async def lei_up() -> tuple[int | None, str]:
    """`lei up --all`을 실행하고 (종료 코드, 출력 끝부분)을 돌려줍니다. 시간 초과면 코드는 None입니다."""
    process = await asyncio.create_subprocess_exec(
        "lei", "up", "--all",
        stdin=asyncio.subprocess.DEVNULL,  # 비밀번호를 물으면 멈추지 말고 바로 실패하게 합니다.
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        return None, f"{TIMEOUT}초 안에 끝나지 않아 중단했습니다."
    return process.returncode, stdout.decode(errors="replace").strip()[-OUTPUT_LIMIT:]


async def run_locked(source: str) -> tuple[int | None, str]:
    async with lock:
        logger.info("lei up start source=%s", source)
        code, output = await lei_up()
        level = logging.INFO if code == 0 else logging.WARNING
        logger.log(level, "lei up done source=%s code=%s\n%s", source, code, output)
        return code, output


async def periodic() -> None:
    await asyncio.sleep(FIRST_DELAY)
    while True:
        if lock.locked():
            logger.info("lei up already running, skipping scheduled run")
        else:
            try:
                await run_locked("timer")
            except OSError:
                logger.exception("lei up failed to start")
        await asyncio.sleep(INTERVAL)


async def up(request: web.Request) -> web.Response:
    if lock.locked():
        return web.json_response({"message": "lei up이 이미 실행 중입니다. 잠시 후 다시 시도하세요."}, status=409)
    try:
        code, output = await run_locked("discord")
    except OSError:
        logger.exception("lei up failed to start")
        return web.json_response({"message": "lei를 실행하지 못했습니다. 서버 로그를 확인하세요."}, status=500)
    if code is None:
        return web.json_response({"message": f"⏱️ {output}"}, status=504)
    icon = "✅" if code == 0 else "⚠️"
    body = f"\n```\n{output}\n```" if output else ""
    return web.json_response({"message": f"{icon} `lei up --all` 종료 코드: {code}{body}"})


async def start_background(app: web.Application) -> None:
    app["periodic"] = asyncio.create_task(periodic())


async def stop_background(app: web.Application) -> None:
    app["periodic"].cancel()


app = web.Application()
app.router.add_post("/up", up)
app.on_startup.append(start_background)
app.on_cleanup.append(stop_background)

if __name__ == "__main__":
    web.run_app(app, host="0.0.0.0", port=8080)
