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

# 추론 코드가 학습 버전과 서빙 버전이 같은지 확인한다: XGBoost 3.4.1(S3-C·N4.x, 되돌림용), CatBoost 1.2.10(N5.x-C·S5.1-C·N6.3-R·S6.3-R),
# LightGBM 4.6.0(N6.2-R·S6.2-R 변화량 회귀, 2026-12-04 추가).
# 이미 있는 numpy·scipy·pandas·scikit-learn은 그대로 두고 세 라이브러리만 더한다(버전이 바뀌었는지 아래 출력으로 확인).
RUN /opt/venv/bin/python -m pip install --no-cache-dir xgboost==3.4.1 catboost==1.2.10 lightgbm==4.6.0 \
 && /opt/venv/bin/python -c "import xgboost, catboost, lightgbm, sklearn, numpy, pandas; print('xgboost', xgboost.__version__, 'catboost', catboost.__version__, 'lightgbm', lightgbm.__version__, 'sklearn', sklearn.__version__, 'numpy', numpy.__version__, 'pandas', pandas.__version__)" \
 && chmod -R a+w /opt/venv/lib/python3.12/site-packages
