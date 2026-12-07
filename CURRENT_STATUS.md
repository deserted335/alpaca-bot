# alpaca-bot 현재 상태와 전환 검토

작성일: 2026-11-19 (한국 시간)

이 문서는 로컬 저장소와 지금까지의 작업 내용을 기준으로 정리했다. 서버의 실시간 상태를 새로 조회한 문서는 아니다. 인증 토큰과 로그인 정보는 포함하지 않는다.

## 목표

AWS Lightsail에 코드와 개발 환경을 두고 Discord에서 지시해 AI가 코드 수정·검증을 수행하게 한다. 변경 내용을 검토한 뒤 GitHub PR로 반영한다. 장기적으로는 앱 개발뿐 아니라 Chisel을 이용한 하드웨어 설계·시뮬레이션 보조에도 사용하려고 한다.

## 저장소와 실행 환경

- 로컬 경로: `/home/projacere/alpaca-bot`
- GitHub: https://github.com/deserted335/alpaca-bot
- 서버: AWS Lightsail, Ubuntu, Docker Engine 및 Docker Compose 설치 완료
- 서버 배포 경로: `~/alpaca-bot`
- 서버 저장소는 GitHub에서 clone하는 방식으로 전환했다. 기존 복사본은 전환 당시 `~/alpaca-bot-backup`에 보관했다.
- 작성 시 로컬 브랜치: `main`, 작업 트리 깨끗함
- 로컬 최신 커밋: `2918078` — PR #1 병합
- 사용자 안내와 결과 설명은 한국어로 제공한다.

## 현재 구조

```text
Discord 사용자
    ↓ 명령
bot 컨테이너 (discord.py)
    ↓ 내부 HTTP 요청
worker 컨테이너 (작업 관리, Docker 제어)
    ├─ 작업별 Claude Code 컨테이너
    ├─ 별도의 검사 컨테이너
    ├─ 결과 패치와 작업 메타데이터 저장
    └─ 사용자가 /pr 실행 시 GitHub 브랜치 및 초안 PR 생성
```

작업 관리자는 Docker 소켓에 접근하므로 호스트 관리자에 준하는 권한을 가진다. 작업 컨테이너에는 Docker 소켓과 봇·GitHub 토큰을 전달하지 않는다. Claude 컨테이너는 구독 로그인 정보가 저장된 홈 볼륨과 인터넷에 접근한다.

## 구현된 기능

| 명령 | 동작 |
| --- | --- |
| `/ping` | 봇 연결 확인 |
| `/run` | 제한된 작업 컨테이너에서 고정된 echo 명령 실행 |
| `/repo_test` | 공개 저장소를 임시 복제하고 README 시험 수정, Python 문법 검사 및 diff 반환 |
| `/develop task:... [file1~3]` | Claude Code로 저장소 복사본 수정(선택적으로 파일·이미지 최대 3개 첨부), 별도 Python 문법 검사, `changes.patch`와 작업 ID 반환 |
| `/pr job_id:...` | 저장된 패치를 기준으로 별도 브랜치를 push하고 초안 PR 생성 |

- 현재 작업 대상은 `deserted335/alpaca-bot` 공개 저장소로 고정되어 있다.
- `/run`, `/repo_test`, `/develop`, `/pr`은 `DISCORD_OWNER_ID`에 지정한 사용자만 실행할 수 있다.
- 한 번에 한 작업을 처리한다.
- Claude는 파일 읽기·검색·수정 도구를 사용하며 Bash 도구는 제공하지 않는다.
- 현재 검사는 Python 문법 검사다. 프로젝트의 전체 테스트나 Chisel 빌드·시뮬레이션을 수행하지 않는다.
- `/develop`은 매번 GitHub 기본 브랜치를 복제해 시작한다. 이전 작업의 코드와 대화를 이어가는 기능은 없다.
- 패치는 GitHub에 자동 반영되지 않는다. PR을 원하지 않으면 `/pr`을 실행하지 않으면 된다.
- `/develop` 이후 기본 브랜치가 바뀌면 `/pr`은 새 작업 실행을 요구한다.
- PR 생성 후 자동 병합·자동 배포는 구현되지 않았다.

## 상태 저장과 인증

- `claude-home` 볼륨: Claude Code 설치 및 로그인 관련 홈 데이터 보관
- `jobs-data` 볼륨: 패치, 기준 커밋·브랜치, 작업 지시, 검사 결과, 생성된 PR URL 보관
- 사용자는 Claude Code 이미지 빌드와 Claude 구독 계정 로그인을 완료했고 실제 개발 요청 동작도 확인했다.
- `profile: manual`은 Claude 서비스를 명시적으로 실행할 때 포함하는 Compose 설정이다. 데이터 보존은 볼륨이 담당한다.
- `.env`에는 Discord 설정과 선택적인 GitHub 토큰을 보관한다. Git 저장소에 커밋하지 않는다.
- GitHub 토큰의 권장 범위는 `alpaca-bot` 저장소 하나, Contents 및 Pull requests 각각 Read and write다.
- Contents 쓰기 권한 자체는 특정 작업 브랜치에만 제한되지 않는다. 기본 브랜치 보호는 GitHub 규칙으로 별도 설정할 수 있다.

## 로그와 Discord 설정

- 슬래시 명령 이름, 실행 사용자·서버·채널 ID 및 메시지 메타데이터를 기록한다.
- 메시지 본문 로그는 `LOG_MESSAGE_CONTENT=true`일 때 활성화한다.
- 본문을 읽으려면 Developer Portal에서도 Message Content Intent를 켜야 한다. 코드에서만 요청하면 `PrivilegedIntentsRequired`로 접속이 실패한다.
- 현재 병합된 변경에는 결과를 Discord 채널로 보내는 처리가 포함되어 있다. 결과가 항상 요청자에게만 보인다고 가정하면 안 된다.
- 봇이 채널에 결과를 보내려면 서버에 봇 멤버로 설치되고 해당 채널의 View Channels, Send Messages, Attach Files 권한이 필요하다.
- 앱 명령만 설치하거나 사용자 계정에만 설치하면 명령은 보이더라도 봇이 서버 멤버가 아닐 수 있다. 서버 초대 시 `bot`, `applications.commands` 범위를 확인한다.

## 확인한 동작과 문제 해결 이력

- 로컬 Docker에서 고정 명령 실행, 저장소 복제, 시험 수정, 문법 검사, diff 반환을 확인했다.
- PR 흐름의 입력 검증, 기준 브랜치 변경 거부, 생성 완료 후 재요청 처리를 모의 응답 테스트로 확인했다.
- 사용자가 실제 `/develop` 동작 성공을 확인했다.
- 실제 PR #1이 병합되어 로컬 및 당시 서버의 `main`에 반영됐다.
- 서버에서 `git pull`만 한 뒤 기능이 바뀌지 않았던 원인은 기존 Docker 이미지였다. 재빌드 후 서버 파일과 컨테이너 코드가 일치함을 확인했다.
- 채널 전송 중 `50001: Missing Access` 오류를 확인했다. 봇의 서버 설치 방식과 채널 접근 권한 확인을 안내했고, 사용자가 다음 단계 진행을 요청했다. 권한 변경 뒤 전송 성공을 별도로 재확인한 기록은 없다.
- `PyNaCl`, `davey` 경고는 음성 기능 관련이며 현재 텍스트 명령 실행 실패 원인이 아니었다.

## 자주 쓰는 운영 명령

서버에서 최신 코드를 실행한다.

```bash
cd ~/alpaca-bot
git pull
docker compose up -d --build
docker compose logs -f
```

`git pull`은 파일을 갱신하고 `docker compose up -d --build`는 실행 이미지를 갱신한다. `Ctrl+C`로 로그 보기만 종료해도 봇은 계속 실행된다.

```bash
docker compose ps
docker compose stop
docker compose start
```

Claude 이미지 빌드와 구독 계정 로그인:

```bash
docker compose --profile manual build claude
docker compose --profile manual run --rm claude auth login
```

## claudecode-discord 전환 검토

비교 대상은 https://github.com/chadingTV/claudecode-discord 이다. README, 의존성, 주요 세션 실행 코드를 살펴봤으며 실제 설치·성능 측정·전환은 하지 않았다.

### 이미 제공하는 기능

- Discord 채널과 프로젝트 디렉터리 연결
- 채널별 Claude 세션 및 이어가기
- 도구 사용 승인·거부와 질문 응답 UI
- 진행 상황 표시, 중단, 메시지 대기열, 첨부 파일 처리
- 사용자 허용 목록과 요청 제한
- Node.js·TypeScript·discord.js·Claude Agent SDK·SQLite 기반

### 전환의 이점

- 대화 이어가기, 승인, 취소, 진행 UI를 직접 구현하는 부담을 줄인다.
- 지속되는 작업 환경에 의존성과 빌드 캐시를 보관하면 반복 개발과 하드웨어 빌드 준비에 유리할 수 있다.
- Discord에서 여러 차례 수정 지시를 주고받는 사용 흐름에 더 잘 맞는다.

### 전환 시 추가할 부분과 비용

- 확인한 세션 실행 코드는 프로젝트 경로를 지정해 SDK를 실행한다. 경로 지정 자체가 컨테이너 격리를 제공하지는 않는다.
- 기존의 작업 환경 분리, 패치 저장, 사용자 요청 후 PR 생성 절차는 별도로 이식해야 한다.
- SDK 실행 환경에 봇 프로세스의 환경변수를 대부분 전달하는 코드가 있어 인증 정보 경계를 점검해야 한다.
- TypeScript·SDK 의존성과 upstream 변경을 관리해야 한다. 큰 자체 수정을 누적하면 업데이트 병합 부담이 커진다.
- 같은 Lightsail 사양을 사용하면 고정 인스턴스 요금은 그대로지만, 동시 세션과 빌드가 늘면 CPU·메모리가 더 필요하다.
- 긴 세션은 문맥 처리량이 커질 수 있다. 이전이 곧 Claude 사용량 절감을 의미하지는 않는다.
- MIT 라이선스이므로 수정·재사용이 가능하며 저작권 및 라이선스 고지를 보존해야 한다.

### 제안한 방향

`claudecode-discord`를 대화 인터페이스의 기반으로 활용하고, 현재의 Git·검증 절차를 가져오는 방향을 추천했다. 사용자가 이 방향의 구현을 확정하거나 전환을 요청한 상태는 아니다.

1. 별도 Discord 봇으로 원본을 시험해 세션 이어가기·중단·승인 기능을 확인한다.
2. 개발용 컨테이너 안에서 실행하고 프로젝트·세션·빌드 캐시를 지속 보관한다.
3. 작업별 Git 브랜치나 worktree를 두어 기본 브랜치를 직접 수정하지 않게 한다.
4. 패치 검토와 초안 PR 생성 절차를 이식한다.
5. Chisel 작업이 필요해지면 JDK·sbt·Verilator 등 실제 도구와 프로젝트 테스트 절차를 추가한다.

참고 자료:

- 프로젝트: https://github.com/chadingTV/claudecode-discord
- 세션 실행 코드: https://github.com/chadingTV/claudecode-discord/blob/main/src/claude/session-manager.ts
- 의존성: https://github.com/chadingTV/claudecode-discord/blob/main/package.json
- 라이선스: https://github.com/chadingTV/claudecode-discord/blob/main/LICENSE
