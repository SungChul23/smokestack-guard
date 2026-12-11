# 팀원이 로컬 PC에서 본인 IAM 사용자로 이 지식 기반을 검색하는 그룹 (spec 016)
#
# - 서버는 서버 역할(agent_access.tf)로 부르고, 로컬 개발·시험은 사람의 IAM 사용자로 부르므로 따로 준다.
# - 서버 역할과 같은 범위: 이 지식 기반 Retrieve, 지식 기반 ID SSM 1개 읽기. + 동기화 시작(StartIngestionJob)·rag-docs 조각 검색(12-11 D 위임)
#   임베딩 호출과 OpenSearch 질의는 지식 기반 서비스 역할(tms-rag-kb)이 하므로 사람에게는 주지 않는다.
# - 그룹은 늘 있고, 정책은 지식 기반·에이전트 연결이 켜졌을 때만 (대상이 함께 생기고 사라짐).

resource "aws_iam_group" "rag_users" {
  name = "tms-rag-users"
}

resource "aws_iam_group_membership" "rag_users" {
  name  = "tms-rag-users"
  group = aws_iam_group.rag_users.name
  users = var.rag_user_names
}

data "aws_iam_policy_document" "rag_users" {
  count = local.agent_access ? 1 : 0

  statement {
    sid       = "RetrieveDocs"
    actions   = ["bedrock:Retrieve"]
    resources = [aws_bedrockagent_knowledge_base.docs[0].arn]
  }

  # 2026-12-11 D 요청: 문서 수정을 위임받아 md를 고쳐 올린 뒤 동기화까지 직접 시작한다(이 지식 기반 하나만).
  # 버킷 쓰기(s3:*)·동기화 상태 보기(bedrock:Get*·List*)는 다른 정책에 이미 있다
  statement {
    sid       = "SyncDocs"
    actions   = ["bedrock:StartIngestionJob"]
    resources = [aws_bedrockagent_knowledge_base.docs[0].arn]
  }

  # 2026-12-11: 동기화 뒤 OpenSearch에 들어간 조각을 직접 검사한다(check_chunks.py, 읽기만).
  # 도메인 안에서 무엇을 읽는지는 FGAC 역할 rag_docs_reader(rag-docs* 검색만)가 정한다(setup_opensearch.py).
  # 도메인 접근 정책에는 tms-log-search 스택이 이 그룹 사용자를 넣는다
  statement {
    sid       = "FindDomain"
    actions   = ["es:DescribeDomain"]
    resources = [local.domain_arn]
  }

  statement {
    sid       = "SearchRagChunks"
    actions   = ["es:ESHttpGet", "es:ESHttpPost", "es:ESHttpHead"]
    resources = ["${local.domain_arn}/rag-docs*"]
  }

  statement {
    sid       = "ReadKnowledgeBaseId"
    actions   = ["ssm:GetParameter", "ssm:GetParameters"]
    resources = [aws_ssm_parameter.kb_id[0].arn]
  }
}

resource "aws_iam_group_policy" "rag_users" {
  count  = local.agent_access ? 1 : 0
  name   = "tms-rag-retrieve"
  group  = aws_iam_group.rag_users.name
  policy = data.aws_iam_policy_document.rag_users[0].json
}
