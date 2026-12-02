# 현황판 읽기 전용 DB 계정 비밀 (020 research R3)
# Terraform은 껍데기(이름)만 만든다. 값 {"username": "tms_ops_reader", "password": "…"}은 사람이 put-secret-value로 넣는다.
# aws_secretsmanager_secret_version을 만들지 않는다(값이 상태 파일에 남지 않게). 자동 교체도 걸지 않는다(DB와 함께 사람이 바꿈).
resource "aws_secretsmanager_secret" "db_reader" {
  name        = var.db_reader_secret_name
  description = "Team ops dashboard read-only DB login {username: tms_ops_reader, password}. Value is put by a person (020)"
}
