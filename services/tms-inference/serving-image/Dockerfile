# 추론 서빙 이미지 (spec 019 T048, research R16)
# AWS sklearn 서빙 이미지(학습과 같은 1.9-0)에 xgboost를 미리 설치한다.
#
# 왜: 서버리스 엔드포인트의 컨테이너는 일반 사용자로 돌고 /opt/venv가 읽기 전용이라,
#     켜질 때 requirements.txt로 설치하면 Permission denied로 시작에 실패한다(2026-12-01 확인).
#     또 이 컨테이너는 켜질 때 추론 코드(sourcedir)를 "pip install ."로 패키지 설치하므로,
#     그 한 번의 설치를 위해 site-packages만 쓰기 가능하게 연다.
#
# 빌드·푸시는 사람이 한다: services/tms-inference/README.md "서빙 이미지"
# SageMaker는 OCI image index(멀티 매니페스트)를 받지 않으므로 반드시 단일 매니페스트로 빌드한다:
#   docker build --platform linux/amd64 --provenance=false --sbom=false -t <저장소>:<태그> .
# 저장소는 태그를 덮어쓸 수 없다(IMMUTABLE). 다시 만들면 새 태그(-r2, -r3 …)를 쓰고 variables.tf sklearn_image_uri를 바꾼다.
FROM 366743142698.dkr.ecr.ap-northeast-2.amazonaws.com/sagemaker-scikit-learn:1.9-0

# E 추론 코드가 xgboost 배포 이름과 버전(3.4.1)을 확인하므로 xgboost 패키지 그대로 설치한다
RUN /opt/venv/bin/python -m pip install --no-cache-dir xgboost==3.4.1 \
 && /opt/venv/bin/python -c "import xgboost, sklearn; print('xgboost', xgboost.__version__, 'sklearn', sklearn.__version__)" \
 && chmod -R a+w /opt/venv/lib/python3.12/site-packages
