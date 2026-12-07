# 팀원·멘토가 본인 IAM 사용자로 Quick 독자(보기)로 스스로 등록하는 그룹 (020 research R15)
#
# - IAM 사용자로 Quick을 처음 열면 "Welcome to Quick ... Continue" 화면이 나온다. 이 권한이 있어야 독자로 등록된다.
# - 자기 자신(${aws:userid})만, 독자로만 등록할 수 있다. 작성자·관리자 등록 권한은 주지 않는다.
# - 대시보드 보기 공유는 services/ops-dashboard/definition/deploy.py(--share-only)가 독자 전원에게 준다.
# - 팀 그룹(tms-member·tms-mentor)은 콘솔에서 만든 것이라 건드리지 않고, 이 그룹에 따로 넣는다(tms-rag-users와 같은 방식).

resource "aws_iam_group" "quick_readers" {
  name = "tms-quick-readers"
}

resource "aws_iam_group_membership" "quick_readers" {
  name  = "tms-quick-readers"
  group = aws_iam_group.quick_readers.name
  users = var.quick_reader_user_names
}

data "aws_iam_policy_document" "quick_readers" {
  statement {
    sid       = "SelfProvisionAsReader"
    actions   = ["quicksight:CreateReader"]
    resources = ["arn:aws:quicksight::${local.account_id}:user/$${aws:userid}"]
  }
}

resource "aws_iam_group_policy" "quick_readers" {
  name   = "tms-quick-self-reader"
  group  = aws_iam_group.quick_readers.name
  policy = data.aws_iam_policy_document.quick_readers.json
}
