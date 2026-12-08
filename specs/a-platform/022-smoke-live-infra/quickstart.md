# Quickstart: 연기 라이브 시연 인프라 (022)

모두 **사람이** 실행한다. Terraform은 PowerShell, 나머지는 WSL. 값이 화면·파일에 남지 않게 적힌 순서대로 한다.

## 0. 재생 키 쌍 만들기 (WSL, 저장소 밖)

```bash
mkdir -p ~/smoke-live-keys && cd ~/smoke-live-keys && chmod 700 .
openssl ecparam -name secp384r1 -genkey -noout -out playback-private.pem
openssl ec -in playback-private.pem -pubout -out playback-public.pem
```

## 1. 계획·적용 (PowerShell)

```powershell
cd E:\study_DE\smokestack-guard\infra\stacks\tms-smoke-live
$env:TF_VAR_alert_email = "<팀 알림 주소>"
$env:TF_VAR_playback_public_key = Get-Content -Raw \\wsl.localhost\Ubuntu\home\<사용자>\smoke-live-keys\playback-public.pem
terraform init
terraform plan
```

**기대**: `Plan: N to add, 0 to change, 0 to destroy`. 만드는 것만 있고, `tms-app-server` 역할 자체나 다른 스택 자원의 변경·삭제가 없다(SC-001). 확인되면 `terraform apply`.

## 2. 비밀값 2개 넣기 (WSL, 값이 화면에 안 나오게)

```bash
# 재생 서명 비밀 키
aws ssm put-parameter --name /tms/smoke-live/playback-private-key --type SecureString --tier Standard \
  --value "file://$HOME/smoke-live-keys/playback-private.pem"
# 송출 키: 채널의 키를 찾아 바로 SSM으로 (출력하지 않음)
CH=$(aws ivs list-channels --query "channels[?name=='tms-smoke-live'].arn" --output text)
KEY_ARN=$(aws ivs list-stream-keys --channel-arn "$CH" --query "streamKeys[0].arn" --output text)
aws ssm put-parameter --name /tms/smoke-live/ivs-stream-key --type SecureString --tier Standard \
  --value "$(aws ivs get-stream-key --arn "$KEY_ARN" --query streamKey.value --output text)"
# 비밀 키 파일 지우기 (공개 키는 남겨도 됨)
shred -u ~/smoke-live-keys/playback-private.pem
```

## 3. 작업자 접근 키 발급 → B에게 따로 전달

```bash
aws iam create-access-key --user-name tms-smoke-live-worker --output json > /tmp/worker-key.json   # 전달 후 바로 지움
```

메신저·저장소·이슈에 붙이지 않는다. 전달 뒤 `shred -u /tmp/worker-key.json`. 90일마다 새로 만들고 옛 키를 비활성화 → 삭제.

## 4. 권한 확인 (작업자 키로, WSL 프로필 `smoke-worker`)

```bash
B=smokestack-vision-live-952900391026
echo '{}' > /tmp/hb.json
aws s3 cp /tmp/hb.json s3://$B/smoke-live/status/latest.json --profile smoke-worker          # 성공
aws s3 rm s3://$B/smoke-live/status/latest.json --profile smoke-worker                      # AccessDenied
aws s3 cp /tmp/hb.json s3://$B/smoke-live/control/viewers/x.json --profile smoke-worker      # AccessDenied
aws s3 ls s3://smokestack-tms-raw-952900391026/ --profile smoke-worker                       # AccessDenied
aws s3 ls s3://$B/smoke-live/control/viewers/ --profile smoke-worker                         # 성공(비어 있어도)
```

## 5. 영상 확인 (시험 송출)

```bash
CH=$(aws ivs list-channels --query "channels[?name=='tms-smoke-live'].arn" --output text)
ING="rtmps://$(aws ivs get-channel --arn "$CH" --query channel.ingestEndpoint --output text):443/app/"   # Terraform 출력 ingest_url과 같음
KEY=$(aws ssm get-parameter --name /tms/smoke-live/ivs-stream-key --with-decryption --query Parameter.Value --output text)
ffmpeg -re -f lavfi -i testsrc=size=1280x720:rate=30 -f lavfi -i anullsrc -t 120 \
  -c:v libx264 -b:v 2500k -g 60 -c:a aac -f flv "${ING}${KEY}"
```

- 송출 중 `aws ivs get-stream --channel-arn "$CH"` → `state: LIVE`.
- 토큰 없이 재생 주소(`output playback_url`)를 브라우저·`curl`로 열면 403(SC-003).
- 서명 토큰으로 열면 재생(토큰 만들기는 B의 API 라우트 또는 B가 준 시험 스크립트로).
- 끝나면 `unset KEY`.

## 6. API 서버 확인 (B의 API 배포 뒤)

- 컨테이너 환경 변수에 `SMOKE_LIVE_*` 5개가 보인다.
- `/api/smoke-live/*`가 상태를 읽고 시청 신호를 쓴다(B 라우트 시험).
- 기존 화면 로그인·대시보드가 그대로 된다(SC-004).

## 7. 비용 확인

- 첫 송출 다음 날 Cost Explorer에서 서비스 이름이 `Amazon Interactive Video Service`인지 확인한다. 다르면 예산 필터 이름을 고친다(research R8).

## 8. B에게 전달

`channel_arn`, `ingest_url`, `bucket`, 작업자 접근 키(따로). 송출 키는 작업자가 SSM에서 읽으므로 전달하지 않는다.
