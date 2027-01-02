import asyncio
import base64
import logging
import os
import io

import aiohttp
import discord
from discord import app_commands

import guild_settings
import maishift_cache
import maishift_check as maishift
import maishift_image


logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("alpaca_bot")

# 소유자 전용 명령을 등록할 개발 서버입니다. 없으면 모든 명령을 전역으로 등록합니다.
_guild_id = os.getenv("DISCORD_GUILD_ID", "").strip()
DEV_GUILD = discord.Object(id=int(_guild_id)) if _guild_id.isdecimal() else None


class AlpacaBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = os.getenv("LOG_MESSAGE_CONTENT", "").lower() in {"1", "true", "yes"}
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        # 공개 명령은 전역으로 등록해 봇을 초대한 모든 서버에서 쓰게 합니다.
        synced = await self.tree.sync()
        logger.info("Synced %d global commands", len(synced))
        if DEV_GUILD is not None:
            # 개발 서버의 길드 명령을 소유자 전용 명령으로 교체합니다(예전 복사본 정리 포함).
            synced = await self.tree.sync(guild=DEV_GUILD)
            logger.info("Synced %d commands to guild %s", len(synced), DEV_GUILD.id)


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


@bot.tree.command(name="run", description="격리된 작업 컨테이너에서 실행을 확인합니다.", guild=DEV_GUILD)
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


@bot.tree.command(name="repo_test", description="저장소 복사본에서 수정과 테스트를 확인합니다.", guild=DEV_GUILD)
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


MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 10 * 1024 * 1024


@bot.tree.command(name="develop", description="Claude에게 저장소 수정 작업을 요청합니다.", guild=DEV_GUILD)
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


@bot.tree.command(name="pr", description="검토한 작업으로 GitHub 초안 PR을 만듭니다.", guild=DEV_GUILD)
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


@bot.tree.command(name="wake", description="데스크탑을 켭니다 (Wake-on-LAN).", guild=DEV_GUILD)
async def wake(interaction: discord.Interaction) -> None:
    owner_id = os.getenv("DISCORD_OWNER_ID", "")
    if not owner_id.isdecimal() or interaction.user.id != int(owner_id):
        await interaction.response.send_message("이 명령을 실행할 권한이 없습니다.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=150)) as session:
            async with session.post("http://worker:8080/wake") as response:
                result = await response.json()
                message = result.get("message", "작업 결과가 없습니다.")
    except (aiohttp.ClientError, TimeoutError):
        logger.exception("Wake request failed")
        message = "작업 서버에 연결할 수 없습니다. 서버 로그를 확인하세요."
    await send_result(interaction, message)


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


LAYOUT_CHOICES = [app_commands.Choice(name=f"{spec.label} ({name})", value=name)
                  for name, spec in maishift_image.LAYOUTS.items()]
LAYOUT_SETTING = "b50_layout"
settings = guild_settings.GuildSettings()


def default_layout() -> str:
    """서버 설정이 없을 때 쓰는 레이아웃입니다. B50_DEFAULT_LAYOUT 환경변수로 바꿀 수 있습니다."""
    name = os.getenv("B50_DEFAULT_LAYOUT", "").strip()
    return name if name in maishift_image.LAYOUTS else maishift_image.DEFAULT_LAYOUT


def guild_layout(guild_id: int | None) -> str:
    """서버 기본 레이아웃을 돌려줍니다. 설정이 없거나 지금 없는 레이아웃이면 전역 기본값을 씁니다."""
    name = settings.get(guild_id, LAYOUT_SETTING)
    return name if name in maishift_image.LAYOUTS else default_layout()


def layout_label(name: str) -> str:
    return f"{maishift_image.LAYOUTS[name].label} ({name})"


@bot.tree.command(name="b50", description="maishift 공개 기록에서 B50(신곡 15 + 구곡 35)을 보여줍니다.")
@app_commands.describe(handle="maishift 핸들", region="지역 (기본값: intl)", style="레이아웃 (기본값: 서버 설정)")
@app_commands.choices(region=REGION_CHOICES, style=LAYOUT_CHOICES)
async def maishift_b50(interaction: discord.Interaction, handle: str,
                       region: app_commands.Choice[str] | None = None,
                       style: app_commands.Choice[str] | None = None) -> None:
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        data, limits = await maishift_get(maishift.profile_path(handle, "/records"), region_params(region))
    except maishift.MaishiftError as err:
        await send_result(interaction, maishift.describe_error(err, handle))
        return
    logger.info("maishift b50 handle=%s remaining=%s", handle, limits.get("remaining"))
    try:
        layout = style.value if style else guild_layout(interaction.guild_id)
        image, ext = await render_b50_image(data, region_params(region)["region"], layout)
    except Exception:
        # 이미지 생성이 실패하면(곡 목록 조회 실패 포함) 기존 텍스트 출력으로 대신합니다.
        logger.exception("B50 image rendering failed handle=%s", handle)
        await send_b50_text(interaction, data, handle)
        return
    sections = maishift_image.b50_sections(data)
    subtotals = " / ".join(f"{label.split()[0]} {subtotal}" for label, _, subtotal in sections)
    total = sum(subtotal for _, _, subtotal in sections)
    content = (f"**@{data.get('handle', handle)}** B50 합계 {total} ({subtotals})\n"
               "-# 데이터: maishift · SEGA와 무관한 비공식 앱")
    file = discord.File(io.BytesIO(image), filename=f"b50_{data.get('handle', handle)}.{ext}")
    await send_result(interaction, content, file=file)


song_index = maishift_cache.SongIndex()
jacket_cache = maishift_cache.JacketCache()


async def render_b50_image(data: dict, region: str, layout: str) -> tuple[bytes, str]:
    """곡 목록과 재킷을 캐시에서 가져와 B50 이미지를 만듭니다."""
    chart_ids = [chart_id for _, entries, _ in maishift_image.b50_sections(data) for chart_id, _ in entries]
    index = await song_index.get(data.get("region") or region, maishift_get, needed=chart_ids)
    urls = [(index.get(chart_id) or {}).get("jacketUrl") for chart_id in chart_ids]
    jackets = await jacket_cache.get_many(urls)
    logger.info("B50 jackets requested=%d loaded=%d", len(set(filter(None, urls))),
                sum(1 for value in jackets.values() if value))
    return await asyncio.to_thread(maishift_image.render_b50, data, index, jackets, layout)


@bot.tree.command(name="b50_style", description="이 서버의 /b50 기본 레이아웃을 보거나 바꿉니다.")
@app_commands.describe(style="새 기본 레이아웃 (비우면 현재 설정을 보여줍니다)")
@app_commands.choices(style=LAYOUT_CHOICES)
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def b50_style(interaction: discord.Interaction, style: app_commands.Choice[str] | None = None) -> None:
    if interaction.guild_id is None:
        await interaction.response.send_message("서버에서만 쓸 수 있는 명령입니다.", ephemeral=True)
        return
    if style is None:
        current = guild_layout(interaction.guild_id)
        options = ", ".join(f"`{name}`" for name in maishift_image.LAYOUTS)
        await interaction.response.send_message(
            f"이 서버의 /b50 기본 레이아웃: **{layout_label(current)}**\n선택지: {options}", ephemeral=True)
        return
    if not interaction.permissions.manage_guild:
        await interaction.response.send_message("서버 관리하기 권한이 있어야 바꿀 수 있습니다.", ephemeral=True)
        return
    await settings.set(interaction.guild_id, LAYOUT_SETTING, style.value)
    logger.info("b50 layout set guild=%s user=%s layout=%s", interaction.guild_id, interaction.user.id, style.value)
    await interaction.response.send_message(
        f"이 서버의 /b50 기본 레이아웃을 **{layout_label(style.value)}**로 바꿨습니다.", ephemeral=True)


async def send_b50_text(interaction: discord.Interaction, data: dict, handle: str) -> None:
    """B50 목록을 텍스트로 보냅니다. 길면 요약과 함께 전체 목록을 파일로 첨부합니다."""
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
    if DEV_GUILD is not None and (message.guild is None or message.guild.id != DEV_GUILD.id):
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
