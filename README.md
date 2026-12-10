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
- `/b50 handle:핸들 [region]` — B50 목록 (10유닛). 메시지 길이 제한을 넘으면 요약과 함께 전체 목록을 텍스트 파일로 첨부합니다.

두 명령은 공개 데이터만 읽으므로 소유자 제한 없이 누구나 실행할 수 있으며, 앱 예산을 함께 사용합니다.

앱 예산은 120유닛이고 초당 2유닛씩 회복됩니다. 오류 안내문은 `python -m unittest tests.test_maishift_check`로 네트워크 없이 확인할 수 있습니다.

## Docker로 실행

1. Discord Developer Portal에서 애플리케이션과 Bot을 만들고 Bot Token을 준비합니다.
2. `.env.example`을 `.env`로 복사한 뒤 `DISCORD_TOKEN`을 채웁니다.
3. 개발 서버에 명령을 바로 등록하려면 `DISCORD_GUILD_ID`에 해당 서버 ID를 설정합니다. 생략하면 명령을 전역으로 등록하며, Discord 반영까지 시간이 걸릴 수 있습니다.
4. Discord OAuth2 URL Generator에서 `bot`과 `applications.commands` 스코프를 선택해 봇을 서버에 초대합니다.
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

## lore 메일 검색 (lei + korgalore)

`lei` 컨테이너가 lore.kernel.org 검색 결과를 Fastmail 폴더로 배달합니다. 단계는 둘로 나뉩니다.

1. lei가 lore에서 받은 메일을 컨테이너 안의 v2 저장소(`~/lei/<이름>`)에 씁니다.
2. 30분(`LEI_INTERVAL`)마다 [korgalore](https://pypi.org/project/korgalore/)의 `kgl pull`이 `lei up`을 돌리고, 새 메일을 Fastmail 폴더 `<이름>`에 JMAP으로 넣습니다. 같은 Message-ID가 이미 폴더에 있으면 건너뜁니다.

lei가 IMAP에 바로 쓰면 원거리 업로드가 느린 동안 lore 연결이 끊기곤 해서 이렇게 나눴습니다.

### 처음 설정

Fastmail에서 Mail 권한 API 토큰을 만들고, 컨테이너 볼륨에 저장합니다.

```sh
docker compose exec -it lei bash
umask 077
cat > ~/.config/korgalore/fastmail-token.txt   # 토큰 붙여넣기, Enter, Ctrl-D
```

`~/.config/korgalore/korgalore.toml`에는 Fastmail 대상만 둡니다.

```toml
[targets.fastmail]
type = "jmap"
server = "https://api.fastmail.com"
username = "me@example.com"
token_file = "/home/lei/.config/korgalore/fastmail-token.txt"
```

검색마다 배달 설정은 `conf.d/<이름>.toml`에 들어가며, `/lei_add`가 만들고 `/lei_forget`이 지웁니다. `.env`의 `LEI_NOTIFY_CHANNEL_ID`에 채널 ID를 넣으면 자동 갱신이 실패하거나 다시 성공할 때 알림을 올립니다.

### Discord 명령 (모두 소유자 전용)

- `/lei_add name query [inbox] [threads] [backfill]` — 검색을 등록합니다. **Fastmail에 `name` 폴더를 먼저 만들어 두세요.** korgalore는 폴더를 경로가 아니라 마지막 이름으로 찾으므로 같은 이름의 폴더가 둘이면 안 됩니다. `backfill`이 켜져 있으면 처음 받은 메일도 넣습니다. 검색어에는 `rt:2.weeks.ago..` 같은 기간 조건이 있어야 하고 `-`로 시작할 수 없습니다.
- `/lei_up` — 지금 `kgl pull`을 실행합니다.
- `/lei_list` — 등록된 검색을 봅니다.
- `/lei_forget name` — 검색, 배달 설정, 서버의 v2 저장소를 지웁니다. Fastmail 폴더와 메일은 남습니다.

`/lei_add`와 `/lei_up`은 접수 메시지를 바로 올리고, 끝나면 결과를 따로 올립니다. 처음 배달은 한 통에 0.7초쯤 걸려 수천 통이면 20분을 넘길 수 있습니다.
