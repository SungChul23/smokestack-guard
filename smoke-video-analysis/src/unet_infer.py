'''
- U-NET 만들기, 불러오기, 추론 (학습, 평가, 영상 분석이 같은 전처리를 쓰게 한 곳에 둠)
'''
import cv2
import numpy as np
import torch

IN_W, IN_H = 640, 352
MEAN = np.array([0.485, 0.456, 0.406], dtype = np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype = np.float32)

def to_tensor(img_bgr):
    '''
        입력 크기로 줄인 BGR 이미지 -> (3, H, W) 정규화 텐서
    '''
    x = (cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255 - MEAN) / STD
    return torch.from_numpy(x.transpose(2, 0, 1).copy())

def build_unet(encoder_weights = None):
    import segmentation_models_pytorch as smp
    return smp.Unet("resnet34", encoder_weights = encoder_weights, classes = 1)

def load_unet(path, device = "cuda"):
    ck = torch.load(path, map_location = device)
    model = build_unet()
    model.load_state_dict(ck["state_dict"])
    return model.to(device).eval()

@torch.no_grad()
def predict_prob(model, img_bgr, out_w, out_h, device = "cuda"):
    '''
        원본 BGR 이미지 -> (out_h, out_w) 연기 확률맵 0~1
    '''
    x = to_tensor(cv2.resize(img_bgr, (IN_W, IN_H), interpolation = cv2.INTER_AREA))[None].to(device)
    with torch.autocast("cuda", dtype = torch.float16):
        logits = model(x)
    prob = torch.sigmoid(logits.float())[0, 0].cpu().numpy()
    return cv2.resize(prob, (out_w, out_h), interpolation = cv2.INTER_LINEAR)
