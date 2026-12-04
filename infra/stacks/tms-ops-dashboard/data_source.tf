# Quick 데이터 소스 (020 research R3·R10)
# data_source_enabled = true는 ① DB에 비밀번호, ② 비밀에 값, ③ Quick 콘솔에서 이 비밀 접근 허용 뒤에 켠다(quickstart §1).

locals {
  quick_principal = "arn:aws:quicksight:${local.region}:${local.account_id}:user/default/${var.quick_admin_user_name}"
  data_source_actions = [
    "quicksight:DescribeDataSource",
    "quicksight:DescribeDataSourcePermissions",
    "quicksight:PassDataSource",
    "quicksight:UpdateDataSource",
    "quicksight:DeleteDataSource",
    "quicksight:UpdateDataSourcePermissions",
  ]
  data_set_actions = [
    "quicksight:DescribeDataSet",
    "quicksight:DescribeDataSetPermissions",
    "quicksight:PassDataSet",
    "quicksight:DescribeIngestion",
    "quicksight:ListIngestions",
    "quicksight:UpdateDataSet",
    "quicksight:DeleteDataSet",
    "quicksight:CreateIngestion",
    "quicksight:CancelIngestion",
    "quicksight:UpdateDataSetPermissions",
  ]
}

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  region     = data.aws_region.current.region
}

resource "aws_quicksight_data_source" "rds" {
  count = var.data_source_enabled ? 1 : 0

  data_source_id = "tms-ops-rds"
  name           = "tms-ops-rds"
  type           = "POSTGRESQL" # RDS 인스턴스는 유형 POSTGRESQL + rds 파라미터(인스턴스 ID)로 지정한다

  parameters {
    rds {
      instance_id = var.db_instance_identifier
      database    = var.db_name
    }
  }

  credentials {
    secret_arn = aws_secretsmanager_secret.db_reader.arn
  }

  vpc_connection_properties {
    vpc_connection_arn = aws_quicksight_vpc_connection.this.arn
  }

  ssl_properties {
    disable_ssl = false
  }

  permission {
    principal = local.quick_principal
    actions   = local.data_source_actions
  }
}
