# alpaca-bot

maimai 기록 조회(maishift API)와 Claude Code 기반 개발 자동화를 제공하는 Discord 봇입니다.

## 명령어

**누구나 사용 가능**

| 명령 | 설명 |
| --- | --- |
| `/ping` | 연결 확인 (`Pong!`) |
| `/profile handle:핸들 [region]` | 이름과 레이팅 조회 |
| `/b50 handle:핸들 [region] [style]` | B50(신곡 15 + 구곡 35) 카드 이미지 |
| `/b50_style [style]` | 서버의 `/b50` 기본 레이아웃 보기/변경 (변경은 **서버 관리하기** 권한 필요) |

`/b50` 레이아웃: `classic`(기본), `gradient`, `band`, `focus`

**소유자 전용** (`DISCORD_OWNER_ID`에 지정한 사용자만)

| 명령 | 설명 |
| --- | --- |
| `/run` | 격리 컨테이너 동작 확인 |
| `/repo_test` | 저장소 복제·문법 검사 테스트 |
| `/develop task:작업내용 [file1~3]` | Claude Code가 코드를 수정해 patch 파일로 전달 |
| `/pr job_id:작업ID` | `/develop` 결과로 초안 PR 생성 |
| `/wake` | 같은 네트워크의 데스크탑 켜기 (Wake-on-LAN) |

> ⚠️ `/repo_test`, `/develop`, `/pr`의 대상 저장소는 `worker.py`에 `deserted335/alpaca-bot`으로 고정돼 있습니다. 직접 운영하려면 이 주소를 본인 저장소로 바꾸세요.

## 빠른 시작 (Docker)

1. [Discord Developer Portal](https://discord.com/developers/applications)에서 앱과 봇을 만들고 토큰을 발급합니다.
2. 프로젝트 루트에 `.env` 파일을 만듭니다.

   ```env
   DISCORD_TOKEN=봇_토큰
   MAISHIFT_API_KEY=maishift_키      # /profile, /b50 사용 시
   ```

3. 봇을 서버에 초대합니다. (`<앱 ID>`는 Developer Portal의 Application ID)

   ```text
   https://discord.com/oauth2/authorize?client_id=<앱 ID>&scope=bot%20applications.commands&permissions=35840
   ```

4. 실행합니다.

   ```sh
   docker compose up -d --build
   docker compose logs -f bot      # 로그 확인
   ```

전역 명령은 Discord를 새로고침해야 보일 수 있습니다.

## 환경변수 (`.env`)

| 이름 | 필수 | 설명 |
| --- | --- | --- |
| `DISCORD_TOKEN` | ✅ | 봇 토큰 |
| `MAISHIFT_API_KEY` | | maishift 설정 › Developer에서 발급. `/profile`, `/b50`에 필요 |
| `DISCORD_GUILD_ID` | | 개발 서버 ID. 설정하면 소유자 전용 명령은 이 서버에만 등록 |
| `DISCORD_OWNER_ID` | | 소유자 전용 명령을 쓸 사용자 ID |
| `GITHUB_TOKEN` | | `/pr`용. 대상 저장소의 Contents·Pull requests 쓰기 권한 |
| `WOL_MAC`, `WOL_HOST`, `WOL_BROADCAST` | | `/wake`로 켤 PC의 MAC 주소, IP, 브로드캐스트 주소 (예: `192.168.0.255`). 봇 서버가 그 PC와 같은 네트워크에 있어야 함 |
| `B50_DEFAULT_LAYOUT` | | `/b50` 전역 기본 레이아웃 (기본 `classic`) |
| `LOG_LEVEL` | | 로그 수준 (기본 `INFO`) |
| `LOG_MESSAGE_CONTENT` | | `true`면 메시지 본문도 기록 (Portal에서 **Message Content Intent** 필요) |

설정을 바꾼 뒤에는 `docker compose up -d --build`로 다시 반영합니다.

## 개발 자동화 설정 (선택)

`/develop`을 쓰려면 Claude Code 이미지를 만들고 Claude 계정에 로그인해야 합니다.

```sh
docker compose --profile manual build claude
docker compose --profile manual run --rm claude auth login
```

- `/develop`은 기본 브랜치를 새로 복제해 수정하고 patch만 돌려줍니다. 자동 반영은 없습니다.
- 패치를 검토한 뒤 `/pr`을 실행하면 `alpaca/작업ID` 브랜치와 초안 PR이 만들어집니다.
- 첨부 파일은 최대 3개, 파일당 8MB, 합계 10MB까지 허용합니다.

> ⚠️ `worker` 컨테이너는 Docker 소켓(호스트 관리자 수준 권한)을 사용합니다. 신뢰하는 저장소와 지시만 사용하세요.

## 로컬 실행

Python 3.12 이상이 필요합니다.

```sh
python -m pip install -r requirements.txt
export DISCORD_TOKEN=봇_토큰
python main.py
```

maishift API만 터미널에서 확인하려면:

```sh
export MAISHIFT_API_KEY=발급받은_키
python maishift_check.py profile 핸들
python maishift_check.py b50 핸들
```

테스트:

```sh
python -m unittest discover tests
```

## 참고

- maishift 앱 예산(120유닛, 초당 2유닛 회복)은 봇을 쓰는 모든 서버가 함께 씁니다. 사용자가 많으면 429(요청 한도 초과)가 날 수 있습니다.
- 곡 목록은 6시간, 재킷 이미지는 디스크에 캐시합니다. maishift 약관은 재킷 재호스팅을 제한하므로 공개 운영 전에 확인하세요.
- 본 봇은 SEGA와 무관한 비공식 앱입니다.
- 포함된 폰트: Noto Sans CJK JP (SIL Open Font License 1.1, `assets/fonts`)
