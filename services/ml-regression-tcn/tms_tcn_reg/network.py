"""과거 방향 패딩을 사용하는 CPU TCN."""
import torch
from torch import nn
from torch.nn import functional as F

from .config import ARCHITECTURE


class ResidualBlock(nn.Module):
    def __init__(self, inputs, channels, kernel_size, dilation, dropout):
        super().__init__()
        self.padding = (kernel_size - 1) * dilation
        self.conv = nn.Conv1d(inputs, channels, kernel_size, dilation=dilation)
        self.skip = nn.Identity() if inputs == channels else nn.Conv1d(inputs, channels, 1)
        self.dropout = nn.Dropout(dropout)

    def forward(self, x):
        causal = self.conv(F.pad(x, (self.padding, 0)))
        return F.relu(self.dropout(F.relu(causal)) + self.skip(x))


class TCNRegressor(nn.Module):
    def __init__(self, sequence_length, auxiliary_features, hidden_channels, kernel_size, dilations, dropout):
        super().__init__()
        self.sequence_length = sequence_length
        self.temporal = nn.Sequential(*[
            ResidualBlock(1 if i == 0 else hidden_channels, hidden_channels, kernel_size, dilation, dropout)
            for i, dilation in enumerate(dilations)
        ])
        self.head = nn.Linear(hidden_channels + auxiliary_features, 1)

    def forward(self, sequence, auxiliary):
        if sequence.ndim != 2 or sequence.shape[1] != self.sequence_length:
            raise ValueError("TCN sequence shape must be (batch, 6)")
        last = self.temporal(sequence.unsqueeze(1))[:, :, -1]
        return self.head(torch.cat((last, auxiliary), dim=1)).squeeze(1)


def build_model():
    return TCNRegressor(**ARCHITECTURE)

