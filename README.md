# alpaca-bot

Python `discord.py`로 만든 Discord 봇입니다. 현재 `/ping` 명령에 `Pong!`으로 응답합니다.

`/run`은 별도 컨테이너에서 고정된 echo 명령을 실행하는 연결 확인용 명령입니다. `.env`에 `DISCORD_OWNER_ID=본인의_숫자_사용자_ID`를 설정해야 실행할 수 있습니다. 한 번에 한 작업만 허용하며 네트워크 없이 실행하고 30초, 메모리 128MB, CPU 0.5개로 제한합니다. 결과는 요청자에게만 보입니다.

`/repo_test`는 공개 `deserted335/alpaca-bot` 저장소를 임시로 복제하고, 격리 컨테이너에서 README에 테스트용 문구를 추가하고 Python 문법을 검사합니다. 변경 diff를 요청자에게 보여주며 원본에는 반영하지 않습니다. 작업 관리자는 GitHub 접근이 필요하며, 작업 컨테이너에는 네트워크가 없습니다.

## Claude Code 로그인 준비

`docker compose --profile manual build claude`로 이미지를 만들고 `docker compose --profile manual run --rm claude auth login`으로 본인이 직접 Claude 구독 계정에 로그인합니다. 로그인 정보는 `claude-home` Docker 볼륨에 보관됩니다. Claude Code가 Anthropic에 접속하려면 네트워크가 필요합니다.

`/develop task:작업내용`은 소유자만 사용할 수 있습니다. GitHub 기본 브랜치를 새로 복제해 Claude Code가 수정하며, 결과를 patch 파일로 전달합니다. 결과를 보내기 전에 요청한 작업 내용을 별도 메시지로 먼저 게시합니다. 변경은 자동으로 반영되지 않습니다. Claude의 Bash 도구는 비활성화하며 별도의 네트워크 없는 컨테이너에서 Python 문법 검사를 실행합니다. 이 검사는 프로젝트의 전체 테스트가 아닙니다. Claude 작업 컨테이너는 인증 볼륨과 인터넷에 접근할 수 있으므로 신뢰하는 저장소와 지시만 사용하세요. 최초 실행 전에 Claude 이미지를 빌드하고 로그인해야 합니다.

`/develop`에는 `file1`~`file3` 옵션으로 참고할 파일이나 이미지(스크린샷, 디자인 시안, 로그 등)를 최대 3개까지 첨부할 수 있습니다. 파일당 8MB, 합계 10MB까지 허용합니다. 첨부 파일은 Claude 컨테이너의 저장소 밖 `/attachments`에 놓이며, Claude가 Read 도구로 확인합니다. Claude가 직접 저장소에 복사하지 않는 한 patch에는 포함되지 않습니다.

패치를 검토한 뒤 `/pr job_id:작업ID`를 실행하면 별도 `alpaca/작업ID` 브랜치를 push하고 초안 PR을 만듭니다. `/develop` 이후 기본 브랜치가 바뀌었으면 새 작업을 요청해야 합니다. 작업 데이터는 `jobs-data` 볼륨에 보관합니다. `.env`의 `GITHUB_TOKEN`에는 대상 저장소의 Contents 쓰기와 Pull requests 쓰기 권한을 가진 GitHub 토큰을 설정하세요. 이 토큰은 작업 관리자에만 전달됩니다. 토큰 설정 후 `docker compose up -d --build`로 반영합니다. PR 생성 중 실패하면 해당 브랜치가 이미 생성됐을 수 있습니다.

작업 관리 컨테이너만 Docker 소켓을 사용합니다. Docker 소켓은 호스트 관리자 수준의 권한을 제공하므로 작업 관리자와 그 내부 네트워크는 신뢰할 수 있는 코드로만 운영해야 합니다. 작업 컨테이너에는 소켓이나 봇 토큰을 전달하지 않습니다.

## maishift API 확인

`maishift_check.py`는 표준 라이브러리만 쓰는 터미널용 스크립트입니다. maishift 설정 › Developer에서 발급한 키를 환경변수로 전달합니다. 키는 저장소에 커밋하지 마세요.

```sh
export MAISHIFT_API_KEY=발급받은_키
python maishift_check.py versions            # 키 테스트 (1유닛)
python maishift_check.py profile 내핸들      # 이름과 레이팅 (5유닛)
python maishift_check.py b50 내핸들          # B50 목록 (10유닛)
python maishift_check.py notfound            # 없는 핸들 → 404 안내 (5유닛)
python maishift_check.py profile 비공개핸들  # 비공개 프로필 → 403 안내 (5유닛)
python maishift_check.py ratelimit 내핸들    # 429가 날 때까지 반복 (앱 예산 120유닛을 모두 씀)
```

Discord에서도 같은 조회를 할 수 있습니다. `.env`에 `MAISHIFT_API_KEY=발급받은_키`를 추가하고 `docker compose up -d --build`로 반영하세요.

- `/profile handle:핸들 [region]` — 이름과 레이팅 (5유닛)
- `/b50 handle:핸들 [region] [style]` — B50 카드 이미지 (10유닛). 신곡 15곡과 구곡 35곡을 재킷과 함께 PNG로 그리고, 본문에는 합계를 씁니다. 이미지를 만들지 못하면 기존 텍스트 목록으로 대신 보냅니다. 메시지 길이 제한을 넘으면 요약과 함께 전체 목록을 텍스트 파일로 첨부합니다.

- `/b50_style [style]` — 이 서버의 `/b50` 기본 레이아웃을 보거나 바꿉니다. 바꾸려면 그 서버의 **서버 관리하기** 권한이 필요하며, 권한이 없는 사람에게는 명령이 보이지 않습니다. 응답은 실행한 사람에게만 보입니다.

`/b50` 레이아웃은 네 가지입니다.

| 이름 | 모양 |
| --- | --- |
| `classic` | 재킷을 왼쪽에 작게 두고 정보를 오른쪽에 씁니다 (1696px 폭) |
| `gradient` | 큰 재킷(240px) 위 아래쪽 그라디언트에 정보를 올립니다 |
| `band` | 큰 재킷 위에 난이도 색 띠와 어두운 하단 패널을 둡니다. 글자가 가장 잘 읽힙니다 |
| `focus` | 재킷 전체를 어둡게 하고 달성률과 랭크를 가운데에 크게 씁니다 |

레이아웃은 `/b50`의 `style` 옵션, 서버 기본값(`/b50_style`), 전역 기본값 순서로 정합니다. 전역 기본값은 `.env`의 `B50_DEFAULT_LAYOUT`(기본 `classic`)입니다. 서버별 설정은 `bot-data` 볼륨의 `guild_settings.json`에 보관합니다. 로컬 실행 시 위치는 `BOT_DATA_DIR`(기본 `./.data`)입니다.

`/b50` 이미지에는 곡 목록(`/api/v1/songs`, 10유닛)이 필요합니다. 곡 목록은 6시간 동안 캐시하므로 처음 실행할 때나 캐시가 만료됐을 때만 10유닛을 더 씁니다. B50에 곡 목록에 없는 곡이 있으면 캐시가 10분보다 오래됐을 때 다시 받습니다. 재킷은 곡 목록의 `jacketUrl`(SEGA 서버)에서 내려받아 `maishift-cache` 볼륨에 보관합니다. 캐시 위치는 `MAISHIFT_CACHE_DIR`로 바꿀 수 있으며 로컬 기본값은 `./.cache/maishift`입니다. maishift 개발자 약관은 재킷을 API가 준 URL로만 쓰고 복사·재호스팅하지 말라고 요구합니다. 디스크 캐시와 Discord 업로드는 이 조건과 충돌할 수 있으니 운영 전에 확인하세요. 이미지 하단에는 출처(maishift)와 SEGA와 무관한 비공식 앱이라는 표기가 들어갑니다.

곡명 표시용으로 Noto Sans CJK JP 폰트(`assets/fonts`, SIL Open Font License 1.1)를 포함합니다. `python maishift_image.py records.json songs.json out.png [레이아웃]`으로 저장한 API 응답에서 재킷 없는 미리보기를 만들 수 있습니다.

두 명령은 공개 데이터만 읽으므로 소유자 제한 없이 누구나 실행할 수 있으며, 앱 예산을 함께 사용합니다.

앱 예산은 120유닛이고 초당 2유닛씩 회복됩니다. 오류 안내문, 이미지 렌더링, 캐시 동작은 `python -m unittest tests.test_maishift_check tests.test_maishift_image tests.test_maishift_cache tests.test_guild_settings`로 외부 네트워크 없이 확인할 수 있습니다.

## Docker로 실행

1. Discord Developer Portal에서 애플리케이션과 Bot을 만들고 Bot Token을 준비합니다.
2. `.env.example`을 `.env`로 복사한 뒤 `DISCORD_TOKEN`을 채웁니다.
3. `DISCORD_GUILD_ID`에 개발 서버 ID를 설정합니다. 소유자 전용 명령(`/run`, `/repo_test`, `/develop`, `/pr`)은 이 서버에만 등록됩니다. `/ping`, `/profile`, `/b50`은 전역으로 등록되어 봇을 초대한 모든 서버에서 쓸 수 있습니다. 생략하면 모든 명령을 전역으로 등록합니다. 전역 명령은 Discord 클라이언트를 새로고침해야 보일 수 있습니다. 메시지 로그는 `DISCORD_GUILD_ID`를 설정했을 때 개발 서버의 메시지만 기록합니다.
4. Discord OAuth2 URL Generator에서 `bot`과 `applications.commands` 스코프를 선택해 봇을 서버에 초대합니다. 다음 URL을 써도 됩니다. `<앱 ID>`는 Developer Portal의 Application ID입니다.

   ```text
   https://discord.com/oauth2/authorize?client_id=<앱 ID>&scope=bot%20applications.commands&permissions=35840
   ```

   이 URL은 View Channels, Send Messages, Attach Files 권한을 요청합니다. 다른 서버에 추가할 때도 같은 URL을 쓰며 설정을 바꿀 필요는 없습니다. 본인이 관리하지 않는 서버에 넣으려면 Developer Portal › Bot의 **Public Bot**을 켜야 합니다. maishift 앱 예산(120유닛, 초당 2유닛 회복)은 모든 서버가 함께 쓰므로 사용자가 늘면 요청 한도 초과(429)가 잦아질 수 있습니다.
5. 실행합니다.

```sh
docker compose up -d --build
```

로그 확인:

```sh
docker compose logs -f bot
```

## 로컬 실행

Python 3.12 이상을 준비하고 의존성을 설치한 다음 `DISCORD_TOKEN`을 환경변수로 지정해 실행합니다.

```sh
python -m pip install -r requirements.txt
python main.py
```

기본적으로 슬래시 명령 이름과 사용자·서버·채널 ID, 수신 메시지의 ID와 작성자·채널 ID를 로그에 기록합니다. 메시지 본문은 기본적으로 기록하지 않습니다. 본문을 확인하려면 Discord Developer Portal의 Bot 설정에서 **Message Content Intent**를 켜고 `.env`에 `LOG_MESSAGE_CONTENT=true`를 추가한 뒤 봇을 재시작하세요. 본문이 로그에 저장되므로 디버깅 후 끄는 것을 권합니다. 메시지 이벤트를 받으려면 봇에 해당 채널 보기 권한도 필요합니다.
