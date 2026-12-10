import asyncio
import base64
import logging
import os
import io

import aiohttp
import discord
from discord import app_commands

import maishift_check as maishift


logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("alpaca_bot")


class AlpacaBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = os.getenv("LOG_MESSAGE_CONTENT", "").lower() in {"1", "true", "yes"}
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        # Guild-scoped commands update immediately and are convenient for development.
        guild_id = os.getenv("DISCORD_GUILD_ID")
        if guild_id:
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Synced commands to guild %s", guild_id)
        else:
            await self.tree.sync()
            logger.info("Synced global commands")
        notify_channel = os.getenv("LEI_NOTIFY_CHANNEL_ID", "")
        if notify_channel.isdecimal():
            self.lei_notify_task = asyncio.create_task(lei_notify_loop(int(notify_channel)))


bot = AlpacaBot()


async def send_result(interaction: discord.Interaction, content: str, file: discord.File | None = None) -> None:
    """작업 결과를 명령을 실행한 텍스트 채널에 일반 메시지로 게시합니다."""
    content = content[:1900]
    channel = interaction.channel
    if isinstance(channel, discord.abc.Messageable):
        try:
            if file:
                await channel.send(content, file=file)
            else:
                await channel.send(content)
        except discord.HTTPException:
            logger.exception("Failed to send result to channel=%s", interaction.channel_id)
            if file:
                file.reset()
        else:
            # 결과를 채널에 게시했으니 본인만 보이는 "생각 중..." 응답은 지웁니다.
            try:
                await interaction.delete_original_response()
            except discord.HTTPException:
                logger.warning("Failed to delete deferred response", exc_info=True)
            return
    # 채널에 보낼 수 없으면(권한 부족, DM 등) 기존 방식으로 대신 응답합니다.
    if file:
        await interaction.followup.send(content, file=file, ephemeral=True)
    else:
        await interaction.followup.send(content, ephemeral=True)


async def send_job_id(interaction: discord.Interaction, job_id: str) -> None:
    """작업 ID만 코드 블록으로 담은 별도 메시지를 보내 복사하기 쉽게 합니다."""
    content = f"```\n{job_id}\n```"
    channel = interaction.channel
    if isinstance(channel, discord.abc.Messageable):
        try:
            await channel.send(content)
            return
        except discord.HTTPException:
            logger.exception("Failed to send job id to channel=%s", interaction.channel_id)
    await interaction.followup.send(content, ephemeral=True)


TASK_MESSAGE_LIMIT = 1900


def split_task_message(task: str) -> list[str]:
    """요청한 작업 내용을 Discord 메시지 길이 제한에 맞게 나눕니다."""
    content = f"📝 **작업 요청**\n{task}"
    return [content[i:i + TASK_MESSAGE_LIMIT] for i in range(0, len(content), TASK_MESSAGE_LIMIT)]


async def send_task(interaction: discord.Interaction, task: str) -> None:
    """요청한 작업 내용을 결과보다 먼저 별도 메시지로 게시합니다."""
    no_mentions = discord.AllowedMentions.none()
    chunks = split_task_message(task)
    channel = interaction.channel
    if isinstance(channel, discord.abc.Messageable):
        try:
            for chunk in chunks:
                await channel.send(chunk, allowed_mentions=no_mentions)
            return
        except discord.HTTPException:
            logger.exception("Failed to send task to channel=%s", interaction.channel_id)
    for chunk in chunks:
        await interaction.followup.send(chunk, ephemeral=True, allowed_mentions=no_mentions)


@bot.tree.command(name="ping", description="Pong으로 응답합니다.")
async def ping(interaction: discord.Interaction) -> None:
    await interaction.response.send_message("Pong!")


@bot.tree.command(name="run", description="격리된 작업 컨테이너에서 실행을 확인합니다.")
async def run(interaction: discord.Interaction) -> None:
    owner_id = os.getenv("DISCORD_OWNER_ID", "")
    if not owner_id.isdecimal() or interaction.user.id != int(owner_id):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as session:
            async with session.post("http://worker:8080/run") as response:
                result = await response.json()
                message = result.get("message", "작업 결과가 없습니다.")
    except (aiohttp.ClientError, TimeoutError):
        logger.exception("Worker request failed")
        message = "작업 서버에 연결할 수 없습니다. 서버 로그를 확인하세요."
    await send_result(interaction, message)


@bot.tree.command(name="repo_test", description="저장소 복사본에서 수정과 테스트를 확인합니다.")
async def repo_test(interaction: discord.Interaction) -> None:
    owner_id = os.getenv("DISCORD_OWNER_ID", "")
    if not owner_id.isdecimal() or interaction.user.id != int(owner_id):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=150)) as session:
            async with session.post("http://worker:8080/repo-test") as response:
                result = await response.json()
                message = result.get("message", "작업 결과가 없습니다.")
    except (aiohttp.ClientError, TimeoutError):
        logger.exception("Repository test request failed")
        message = "작업 서버에 연결할 수 없습니다. 서버 로그를 확인하세요."
    await send_result(interaction, message)


LEI_URL = "http://lei:8080"
# /lei_add는 lore에서 받기(최대 600초)와 Fastmail 배달(최대 3600초씩)을 이어서 하므로 넉넉히 기다립니다.
# 결과는 채널 메시지로 올리므로 커맨드 응답의 15분 제한과는 상관없습니다.
LEI_TIMEOUT = aiohttp.ClientTimeout(total=8400)
NO_MENTIONS = discord.AllowedMentions.none()


def is_owner(interaction: discord.Interaction) -> bool:
    owner_id = os.getenv("DISCORD_OWNER_ID", "")
    return owner_id.isdecimal() and interaction.user.id == int(owner_id)


async def lei_request(method: str, path: str, payload: dict | None = None) -> str:
    """lei 서버에 요청하고 결과 메시지를 돌려줍니다. 실패도 메시지로 돌려줍니다."""
    try:
        async with aiohttp.ClientSession(timeout=LEI_TIMEOUT) as session:
            async with session.request(method, LEI_URL + path, json=payload) as response:
                result = await response.json()
                return result.get("message", "lei 결과가 없습니다.")
    except (aiohttp.ClientError, TimeoutError, ValueError):
        logger.exception("lei request failed path=%s", path)
        return "⚠️ lei 서버에 연결할 수 없거나 시간이 초과됐습니다. 서버 로그를 확인하세요."


async def post_to_channel(interaction: discord.Interaction, content: str) -> None:
    """결과를 채널에 새 메시지로 올립니다. 채널 메시지는 커맨드 응답의 15분 제한을 받지 않습니다."""
    content = content[:1900]
    channel = interaction.channel
    if isinstance(channel, discord.abc.Messageable):
        try:
            await channel.send(content, allowed_mentions=NO_MENTIONS)
            return
        except discord.HTTPException:
            logger.exception("Failed to send lei result to channel=%s", interaction.channel_id)
    await interaction.followup.send(content, ephemeral=True, allowed_mentions=NO_MENTIONS)


async def accept_then_report(interaction: discord.Interaction, accepted: str,
                             method: str, path: str, payload: dict | None = None) -> None:
    """접수 메시지를 바로 올리고, lei 작업이 끝나면 결과를 따로 올립니다."""
    await interaction.response.send_message(accepted, allowed_mentions=NO_MENTIONS)
    await post_to_channel(interaction, await lei_request(method, path, payload))


@bot.tree.command(name="lei_up", description="lore 메일 검색을 지금 갱신하고 Fastmail로 배달합니다(kgl pull).")
async def lei_up(interaction: discord.Interaction) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    await accept_then_report(interaction, "📥 `kgl pull` 접수했습니다. 끝나면 결과를 올리겠습니다.",
                             "POST", "/up")


@bot.tree.command(name="lei_add", description="lore 메일 검색을 등록하고 Fastmail 폴더로 배달합니다.")
@app_commands.describe(name="Fastmail 폴더 이름. 먼저 만들어 둘 것 (예: rocket)",
                       query="lei 검색어. 기간 조건 필수 (예: s:\"accel/rocket\" AND rt:2.weeks.ago..)",
                       inbox="lore 인박스 (기본값: all, 예: linux-staging, dri-devel)",
                       threads="스레드 전체 받기 -t (기본값: 켜짐)",
                       backfill="처음 받은 메일도 Fastmail에 넣기 (기본값: 켜짐)")
async def lei_add(interaction: discord.Interaction, name: str, query: str,
                  inbox: str = "all", threads: bool = True, backfill: bool = True) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    accepted = (f"📥 `{name}` 검색 등록을 접수했습니다. 끝나면 결과를 올리겠습니다.\n"
                f"인박스 `{inbox}` · 스레드 {'켜짐' if threads else '꺼짐'} · 처음 받은 메일 {'넣음' if backfill else '안 넣음'}"
                f"\n```\n{query[:500]}\n```")
    await accept_then_report(interaction, accepted, "POST", "/add",
                             {"name": name, "query": query, "inbox": inbox, "threads": threads, "backfill": backfill})


@bot.tree.command(name="lei_list", description="등록된 lore 메일 검색(lei) 목록을 보여줍니다.")
async def lei_list(interaction: discord.Interaction) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    await send_result(interaction, await lei_request("GET", "/list"))


@bot.tree.command(name="lei_forget", description="lore 메일 검색과 배달 설정을 지웁니다. Fastmail 메일은 남습니다.")
@app_commands.describe(name="/lei_list에 보이는 검색 이름")
async def lei_forget(interaction: discord.Interaction, name: str) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    await send_result(interaction, await lei_request("POST", "/forget", {"name": name}))


LEI_NOTIFY_INTERVAL = 60


async def lei_notify_loop(channel_id: int) -> None:
    """lei 자동 실행이 실패하거나 다시 성공하면 알림 채널에 올립니다."""
    await bot.wait_until_ready()
    seen: int | None = None  # 처음에는 지난 기록을 다시 올리지 않고 현재 위치만 기억합니다.
    while True:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                async with session.get(LEI_URL + "/events", params={"after": str(seen or 0)}) as response:
                    data = await response.json()
            latest = int(data.get("latest", 0))
            if seen is not None and latest < seen:
                # lei 컨테이너가 재시작돼 번호가 처음부터 다시 시작됐으니 처음부터 다시 받습니다.
                seen = 0
                continue
            new_events = [] if seen is None else data.get("events", [])
            seen = latest
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            for event in new_events:
                if event.get("kind") == "timer_recovered":
                    text = "✅ lei 자동 갱신이 다시 성공했습니다."
                else:
                    body = event.get("output") or ""
                    text = "⚠️ lei 자동 갱신 실패" + (f"\n{body}" if body else "")
                await channel.send(text[:1900], allowed_mentions=NO_MENTIONS)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("lei notify check failed", exc_info=True)
        await asyncio.sleep(LEI_NOTIFY_INTERVAL)


MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 10 * 1024 * 1024


@bot.tree.command(name="develop", description="Claude에게 저장소 수정 작업을 요청합니다.")
@app_commands.describe(task="수행할 작업", file1="참고할 파일이나 이미지 (선택)",
                       file2="참고할 파일이나 이미지 (선택)", file3="참고할 파일이나 이미지 (선택)")
async def develop(interaction: discord.Interaction, task: str,
                  file1: discord.Attachment | None = None,
                  file2: discord.Attachment | None = None,
                  file3: discord.Attachment | None = None) -> None:
    owner_id = os.getenv("DISCORD_OWNER_ID", "")
    if not owner_id.isdecimal() or interaction.user.id != int(owner_id):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    files = [f for f in (file1, file2, file3) if f is not None]
    if any(f.size > MAX_ATTACHMENT_BYTES for f in files) or sum(f.size for f in files) > MAX_TOTAL_ATTACHMENT_BYTES:
        await interaction.response.send_message("첨부 파일은 파일당 8MB, 합계 10MB까지 가능합니다.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        attachments = [
            {"filename": f.filename, "data": base64.b64encode(await f.read()).decode("ascii")}
            for f in files
        ]
    except discord.HTTPException:
        logger.exception("Attachment download failed")
        await send_task(interaction, task)
        await send_result(interaction, "첨부 파일을 내려받지 못했습니다. 다시 시도해 주세요.")
        return
    payload: dict[str, object] = {"task": task}
    if attachments:
        payload["attachments"] = attachments
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600)) as session:
            async with session.post("http://worker:8080/develop", json=payload) as response:
                result = await response.json()
    except (aiohttp.ClientError, TimeoutError):
        logger.exception("Development request failed")
        await send_task(interaction, task)
        await send_result(interaction, "작업 서버에 연결할 수 없거나 시간이 초과됐습니다.")
        return
    message = result.get("message", "작업 결과가 없습니다.")
    diff = result.get("diff", "")
    job_id = result.get("job_id", "")
    # 요청한 작업 내용을 먼저 별도 메시지로 보낸 뒤 결과를 보냅니다.
    await send_task(interaction, task)
    if diff:
        attachment = discord.File(io.BytesIO(diff.encode("utf-8")), filename="changes.patch")
        await send_result(interaction, message, file=attachment)
    else:
        await send_result(interaction, message)
    if job_id:
        await send_job_id(interaction, job_id)


@bot.tree.command(name="pr", description="검토한 작업으로 GitHub 초안 PR을 만듭니다.")
@app_commands.describe(job_id="/develop 결과에 표시된 작업 ID")
async def create_pr(interaction: discord.Interaction, job_id: str) -> None:
    owner_id = os.getenv("DISCORD_OWNER_ID", "")
    if not owner_id.isdecimal() or interaction.user.id != int(owner_id):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180)) as session:
            async with session.post("http://worker:8080/pr", json={"job_id": job_id}) as response:
                result = await response.json()
        await send_result(interaction, result.get("message", "PR 결과가 없습니다."))
    except (aiohttp.ClientError, TimeoutError):
        logger.exception("PR request failed")
        await send_result(interaction, "PR 요청에 실패했습니다. GitHub 브랜치와 서버 로그를 확인하세요.")


REGION_CHOICES = [
    app_commands.Choice(name="국제판 (intl)", value="intl"),
    app_commands.Choice(name="일본판 (jp)", value="jp"),
    app_commands.Choice(name="북미 (na)", value="na"),
]


async def maishift_get(path: str, params: dict[str, str] | None = None) -> tuple[dict, dict]:
    """maishift API에 GET 요청을 보내 (JSON 본문, 레이트 리밋 정보)를 돌려줍니다.

    실패하면 maishift_check.MaishiftError를 발생시킵니다.
    """
    api_key = os.getenv("MAISHIFT_API_KEY", "").strip()
    if not api_key:
        raise maishift.MaishiftError(401, "missing_api_key", "MAISHIFT_API_KEY가 설정되지 않았습니다.")
    headers = {"X-API-Key": api_key, "Accept": "application/json", "User-Agent": maishift.USER_AGENT}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=maishift.TIMEOUT)) as session:
            async with session.get(maishift.BASE_URL + path, params=params, headers=headers) as response:
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = {}
                if response.status >= 400:
                    error = body.get("error", {}) if isinstance(body, dict) else {}
                    raise maishift.MaishiftError(
                        response.status, error.get("code"), error.get("message", response.reason or ""),
                        maishift._int_or_none(response.headers.get("Retry-After")))
                limits = {
                    "limit": maishift._int_or_none(response.headers.get("X-RateLimit-Limit")),
                    "remaining": maishift._int_or_none(response.headers.get("X-RateLimit-Remaining")),
                }
                return body, limits
    except (aiohttp.ClientError, TimeoutError) as err:
        raise maishift.MaishiftError(None, None, f"연결 실패: {err}") from None


DEFAULT_REGION = "intl"


def region_params(region: app_commands.Choice[str] | None) -> dict[str, str]:
    return {"region": region.value if region else DEFAULT_REGION}


@bot.tree.command(name="profile", description="maishift 공개 프로필의 이름과 레이팅을 조회합니다.")
@app_commands.describe(handle="maishift 핸들", region="지역 (기본값: intl)")
@app_commands.choices(region=REGION_CHOICES)
async def maishift_profile(interaction: discord.Interaction, handle: str,
                           region: app_commands.Choice[str] | None = None) -> None:
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        data, limits = await maishift_get(maishift.profile_path(handle), region_params(region))
    except maishift.MaishiftError as err:
        await send_result(interaction, maishift.describe_error(err, handle))
        return
    logger.info("maishift profile handle=%s remaining=%s", handle, limits.get("remaining"))
    await send_result(interaction, maishift.format_profile(data))


@bot.tree.command(name="b50", description="maishift 공개 기록에서 B50(신곡 15 + 구곡 35)을 보여줍니다.")
@app_commands.describe(handle="maishift 핸들", region="지역 (기본값: intl)")
@app_commands.choices(region=REGION_CHOICES)
async def maishift_b50(interaction: discord.Interaction, handle: str,
                       region: app_commands.Choice[str] | None = None) -> None:
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        data, limits = await maishift_get(maishift.profile_path(handle, "/records"), region_params(region))
    except maishift.MaishiftError as err:
        await send_result(interaction, maishift.describe_error(err, handle))
        return
    logger.info("maishift b50 handle=%s remaining=%s", handle, limits.get("remaining"))
    text = maishift.format_b50(data)
    block = f"```\n{text}\n```"
    if len(block) <= 1900:
        await send_result(interaction, block)
        return
    # 메시지 길이 제한을 넘으면 요약만 본문에 쓰고 전체 목록은 파일로 첨부합니다.
    lines = text.splitlines()
    summary = f"```\n{lines[0]}\n{lines[-1]}\n```전체 목록은 첨부 파일을 확인하세요."
    file = discord.File(io.BytesIO(text.encode("utf-8")), filename=f"b50_{data.get('handle', handle)}.txt")
    await send_result(interaction, summary, file=file)


@bot.event
async def on_ready() -> None:
    logger.info("Logged in as %s", bot.user)


@bot.event
async def on_interaction(interaction: discord.Interaction) -> None:
    if interaction.type is discord.InteractionType.application_command:
        logger.info("Command name=%s user=%s guild=%s channel=%s",
                    (interaction.data or {}).get("name"), interaction.user.id,
                    interaction.guild_id, interaction.channel_id)


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author == bot.user:
        return
    logger.info("Message user=%s guild=%s channel=%s message=%s",
                message.author.id, message.guild.id if message.guild else None,
                message.channel.id, message.id)
    if bot.intents.message_content:
        logger.info("Message content message=%s content=%r", message.id, message.content)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    logger.error("Command failed user=%s channel=%s", interaction.user.id,
                 interaction.channel_id, exc_info=(type(error), error, error.__traceback__))
    if interaction.response.is_done():
        await interaction.followup.send("명령 실행 중 오류가 발생했습니다.", ephemeral=True)
    else:
        await interaction.response.send_message("명령 실행 중 오류가 발생했습니다.", ephemeral=True)


def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN 환경변수를 설정해주세요.")
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()
