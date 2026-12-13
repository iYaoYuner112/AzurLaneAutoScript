"""雷达问号扫描窗（对齐 AzurPilot）。

事件图标被舰队模型 / 装置挡住时，大图的模板匹配会闪断，雷达小地图上的白色问号
是纯颜色检测、稳定得多，是这种情况下唯一可靠的来源。窗口窄一格，就是漏判一格。

AzurPilot #1588 之后只读候选格（不再全量预测 89 格），所以这里也按格回答，
不再伪造整张视图的标志。
"""

from types import SimpleNamespace

import numpy as np

from module.os.radar import Radar

# AzurPilot `Radar.predict_question` 扫描的偏移，顺序也照抄。
AZURPILOT_OFFSETS = [
    (0, 1), (-1, 0), (1, 0), (0, -1),
    (1, 1), (-1, 1), (1, -1), (-1, -1),
    (0, -2), (0, -3),
    (-2, 0), (2, 0), (0, 2),
    (-3, 0), (3, 0),
]

# 720p 全黑截图：掩码需要一个真实的图像数组，识别结果全由替身给出。
BLANK_IMAGE = np.zeros((720, 1280, 3), dtype=np.uint8)


def make_radar():
    """跳过截图识别，只按格子标志回答。"""
    radar = Radar(config=SimpleNamespace(MAP_HAS_SIREN=False))
    radar.questions = set()
    radar.ports = set()
    for location, grid in radar.grids.items():
        grid.is_fleet = False
        grid.predict_question = (lambda loc: lambda image=None: loc in radar.questions)(location)
        grid.predict_port = (lambda loc: lambda image=None: loc in radar.ports)(location)
    return radar


def mark(radar, location, kind="question"):
    cell = radar.questions if kind == "question" else radar.ports
    cell.add(location)


def test_every_azurpilot_offset_is_scanned():
    """AP 扫的每个偏移，单独放一个问号都应该找得到。"""
    for offset in AZURPILOT_OFFSETS:
        radar = make_radar()
        mark(radar, offset)
        assert radar.predict_question(BLANK_IMAGE, in_port=True) == offset, offset


def test_near_offsets_win_over_far_ones():
    """同时有多个问号时按近距优先返回。"""
    radar = make_radar()
    mark(radar, (0, -3))
    mark(radar, (0, -2))
    assert radar.predict_question(BLANK_IMAGE) == (0, -2)

    radar = make_radar()
    mark(radar, (3, 0))
    mark(radar, (-1, 0))
    assert radar.predict_question(BLANK_IMAGE) == (-1, 0)


def test_far_below_is_not_scanned():
    """正下方 3 格超出本地视野，转换不成可点格子，扫了只耗重试。"""
    radar = make_radar()
    mark(radar, (0, 3))
    assert radar.predict_question(BLANK_IMAGE) is None


def test_in_port_switch_applies_to_the_whole_window():
    """in_port=False 时港口当问号，新加的偏移同样适用。"""
    radar = make_radar()
    mark(radar, (2, 0), kind="port")
    assert radar.predict_question(BLANK_IMAGE, in_port=False) == (2, 0)

    radar = make_radar()
    mark(radar, (2, 0), kind="port")
    assert radar.predict_question(BLANK_IMAGE, in_port=True) is None


def test_question_next_to_a_port_is_dropped():
    """港口旁边的问号是港口读错，仍按紧邻规则丢掉（原先由全局修正处理）。"""
    radar = make_radar()
    mark(radar, (0, -2))
    mark(radar, (1, -2), kind="port")
    assert radar.predict_question(BLANK_IMAGE) is None

    # 港口离得远，问号照常返回。
    radar = make_radar()
    mark(radar, (0, -2))
    mark(radar, (3, 0), kind="port")
    assert radar.predict_question(BLANK_IMAGE) == (0, -2)
