"""국내 실측 Athena 조회와 배치 크기 검증."""
from .config import ATHENA_DATABASE, ATHENA_WORKGROUP


def _batch_size(value):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("batch_size는 양의 정수여야 합니다")
    return value


def _read_athena_batches(sql, *, batch_size, boto3_session=None):
    _batch_size(batch_size)
    import awswrangler as wr

    return wr.athena.read_sql_query(
        sql=sql, database=ATHENA_DATABASE, workgroup=ATHENA_WORKGROUP,
        ctas_approach=False, unload_approach=False, chunksize=batch_size,
        boto3_session=boto3_session, keep_files=True,
    )
