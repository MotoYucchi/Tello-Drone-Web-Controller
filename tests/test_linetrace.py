"""
LineTrace Algorithm & Engine 単体テスト
"""

import pytest
import numpy as np
import cv2

from src.linetrace.algorithm import LineTraceAlgorithm
from src.linetrace.engine import LineTraceEngine, LineTraceParams


def create_test_image_with_line(line_type="straight"):
    """テスト用の合成画像を作成 (480x360, BGR)"""
    img = np.zeros((360, 480, 3), dtype=np.uint8)  # 黒背景

    if line_type == "straight":
        # 中央を垂直に走る赤色の線 (幅14px)
        # 赤色: BGR (0, 0, 255) -> HSV (0, 255, 255)
        cv2.line(img, (240, 360), (240, 100), (0, 0, 255), 14)

    elif line_type == "diagonal_right":
        # 右に傾いた赤色の線
        cv2.line(img, (200, 360), (320, 100), (0, 0, 255), 14)

    elif line_type == "corner_right":
        # 下部から垂直に上がり、途中で右へ90度直角に折れ曲がる線
        cv2.line(img, (240, 360), (240, 200), (0, 0, 255), 14)
        cv2.line(img, (240, 200), (400, 200), (0, 0, 255), 14)

    return img


def test_straight_line_detection_standard():
    """通常機体での直線検出テスト"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    img = create_test_image_with_line("straight")
    result = engine.process_frame(img)

    assert result.detected is True
    # ほぼ画面中央(240px)付近で検出されること
    assert abs(result.center_x - 240) < 30
    # 直線なので角度はほぼ0度
    assert abs(result.angle_deg) < 15.0
    # 通常機体なので lr_value は 0
    assert result.lr_value == 0
    # 直進前進速度が出ていること
    assert result.forward_speed > 0


def test_straight_line_detection_downward():
    """改造機体 (ほぼ真下カメラ) での直線検出テスト"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "downward"

    img = create_test_image_with_line("straight")
    result = engine.process_frame(img)

    assert result.detected is True
    assert abs(result.center_x - 240) < 30
    assert abs(result.angle_deg) < 15.0
    assert result.forward_speed > 0


def test_diagonal_line_detection():
    """傾いた線の角度検出テスト"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    img = create_test_image_with_line("diagonal_right")
    result = engine.process_frame(img)

    assert result.detected is True
    # 右傾きなので angle_deg > 0
    assert result.angle_deg > 5.0
    # 通常機体は右傾きに対して右旋回 (+yaw)
    assert result.yaw_value > 0


def test_corner_detection():
    """直角コーナー検出テスト"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    img = create_test_image_with_line("corner_right")
    result = engine.process_frame(img)

    assert result.detected is True
    # コーナー判定が立っていること
    assert result.is_corner is True
    assert result.corner_dir == "right"
    # コーナーでの右旋回
    assert result.yaw_value > 0


def test_downward_mode_lateral_control():
    """改造機体での左右並進移動 (lr) 制御テスト"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "downward"
    engine.params.deadzone = 5.0

    # 右寄りの線 (x=300)
    img = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img, (320, 360), (320, 100), (0, 0, 255), 14)

    result = engine.process_frame(img)
    assert result.detected is True
    # 右にずれているため lr > 0 (右へ並進)
    assert result.lr_value > 0


def test_color_presets():
    """色プリセットの切替テスト"""
    engine = LineTraceEngine()
    assert engine.apply_preset('blue') is True
    assert engine.params.h_min == 100
    assert engine.params.h_max == 130

    assert engine.apply_preset('yellow') is True
    assert engine.params.h_min == 20

    assert engine.apply_preset('invalid_color') is False


def test_curved_line_tracking():
    """くねくね（曲線/S字）の追跡テスト"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    # くねくね曲線を短い線分の連続として描画
    img = np.zeros((360, 480, 3), dtype=np.uint8)
    pts = [
        (240, 360),
        (230, 310),
        (210, 260),
        (230, 210),
        (260, 160),
        (280, 110),
    ]
    for i in range(len(pts) - 1):
        cv2.line(img, pts[i], pts[i+1], (0, 0, 255), 14)

    result = engine.process_frame(img)
    assert result.detected is True
    assert result.forward_speed > 0


def test_noise_immunity():
    """背景に同系色の孤立ノイズが存在してもドローン手前の主ラインを追跡できるか検証"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    img = np.zeros((360, 480, 3), dtype=np.uint8)
    # ドローン直近の主ライン (下部中央)
    cv2.line(img, (240, 360), (240, 220), (0, 0, 255), 14)

    # 画面上部・端に同系色のノイズ物体
    cv2.circle(img, (80, 50), 30, (0, 0, 255), -1)
    cv2.line(img, (40, 80), (120, 80), (0, 0, 255), 14)

    result = engine.process_frame(img)
    assert result.detected is True
    # 主ライン(x=240付近)を追跡していること (ノイズ物体 x=80 に引っ張られない)
    assert abs(result.center_x - 240) < 30


def test_anti_wobble_damping():
    """ふらふら防止: ダンピング制動により急激なオーバーシュートが抑制されることの検証"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    # 1フレーム目: 右に大きくズレた線 (x=320)
    img1 = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img1, (320, 360), (320, 100), (0, 0, 255), 14)
    res1 = engine.process_frame(img1)
    assert res1.detected is True
    yaw1 = res1.yaw_value

    # 2フレーム目: 中心に向かって急速に戻っている線 (x=270)
    # ダンピング制動が働き、旋回指令が抑制されていること
    time.sleep(0.04)
    img2 = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img2, (270, 360), (270, 100), (0, 0, 255), 14)
    res2 = engine.process_frame(img2)
    assert res2.detected is True
    # 急速に復帰しているため、yaw指令はyaw1より抑制される
    assert res2.yaw_value <= yaw1


def test_line_lost_auto_recovery_search():
    """ラインロスト時自動探索: 見失った方向へ自動スキャンし、再捕捉で即座に追従へ復帰することの検証"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.active = True
    engine.params.auto_recovery = True

    # 1. 右寄りのラインを追従中 (x=300)
    img_right = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_right, (300, 360), (300, 100), (0, 0, 255), 14)
    res1 = engine.process_frame(img_right)
    assert res1.detected is True
    assert res1.tracking_state == 'tracking'

    # 2. ラインをロスト (真っ黒な画像)
    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    # 0.6秒経過させて探索フェーズへ
    engine._last_seen_time = time.time() - 0.8
    res_search = engine.process_frame(blank)

    assert res_search.detected is False
    assert res_search.tracking_state == 'searching'
    # 右にラインがあったので、右方向(yaw > 0)をスキャンし、前進暴走せずバックトラック後退(fb <= 0)していること
    rc = engine.get_rc_values(res_search)
    assert rc['fb'] <= 0, "探索中は暴走を防ぐため前進(fb > 0)しないこと"
    assert rc['fb'] == -30, "デフォルトでバックトラック有効のため後退速度30で引き戻すこと"
    assert rc['yaw'] > 0, "直前位置(右)を自動スキャンしていること"

    # 3. ラインが再検出されたら、手動介入なしで即座に追従へ復帰
    res_reacquired = engine.process_frame(img_right)
    assert res_reacquired.detected is True
    assert res_reacquired.tracking_state == 'tracking'
    assert res_reacquired.forward_speed > 0


def test_standard_mode_corner_overshoot_recovery():
    """
    通常機体 (前方微下向きカメラ) 向けコーナー通り過ぎ復帰テスト:
    直前の数フレームでcorner_dirが'none'になってもコーナー記憶が失われず、
    ロスト時に記憶方向への旋回 + 微後退(fb < 0)を実行して立ち往生を防ぐこと。
    """
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"
    engine.active = True
    engine.params.auto_recovery = True

    # 1. 右直角コーナーを検出したフレーム
    img_corner = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_corner, (240, 360), (240, 240), (0, 0, 255), 14) # 縦線
    cv2.line(img_corner, (240, 240), (400, 240), (0, 0, 255), 14) # 右折横線
    res1 = engine.process_frame(img_corner)
    assert res1.detected is True
    assert res1.is_corner is True
    assert res1.corner_dir == 'right'
    assert engine._recent_corner_dir == 'right'

    # 2. 通り過ぎる直前のフレーム: コーナー横線がフレーム外に出て直線だけが映り corner_dir='none' になる
    img_straight = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_straight, (240, 360), (240, 200), (0, 0, 255), 14)
    res2 = engine.process_frame(img_straight)
    assert res2.detected is True
    # 重要な検証: 直前フレームでコーナー未検出('none')になっても、直近の有効コーナー履歴が消去されず残っていること！
    assert res2.corner_dir == 'none'
    assert engine._recent_corner_dir == 'right', "コーナー記憶が直前フレームで消去されてはいけません"

    # 3. 通り過ぎてラインを完全にロスト (真っ黒フレーム)
    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    engine._last_seen_time = time.time() - 0.8 # 0.8秒経過でPhase 2へ
    res_search = engine.process_frame(blank)

    assert res_search.detected is False
    assert res_search.tracking_state == 'searching'
    rc = engine.get_rc_values(res_search)
    assert rc['yaw'] > 0, "記憶された右コーナーへ首を振っていること"
    assert rc['fb'] < 0, "通常機体で通り過ぎたラインを引き戻すため微後退(fb < 0)していること"
    assert "コーナー復帰中" in res_search.status_message


def test_corner_recovery_back_speed_up_to_48():
    """コーナー復帰後退の最大値48設定テスト"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"
    engine.active = True
    engine.params.auto_recovery = True
    engine.params.corner_recovery_back_speed = 48

    # コーナー検出
    img_corner = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_corner, (240, 360), (240, 240), (0, 0, 255), 14)
    cv2.line(img_corner, (240, 240), (400, 240), (0, 0, 255), 14)
    engine.process_frame(img_corner)

    # ロスト
    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    engine._last_seen_time = time.time() - 1.0
    res = engine.process_frame(blank)
    rc = engine.get_rc_values(res)
    assert rc['fb'] == -48, "後退速度48が正確に出力されること"


def test_corner_memory_retention_extended():
    """コーナー検出フレームの保持時間大幅延長テスト (10秒以上保持)"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"
    engine.active = True
    engine.params.corner_memory_sec = 10.0

    img_corner = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_corner, (240, 360), (240, 240), (0, 0, 255), 14)
    cv2.line(img_corner, (240, 240), (400, 240), (0, 0, 255), 14)
    engine.process_frame(img_corner)
    assert engine._recent_corner_dir == 'right'

    # 6秒経過後もコーナー記憶が保持されていること (以前の3秒制限を大きく超えても維持)
    engine._last_corner_time = time.time() - 6.0
    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    engine._last_seen_time = time.time() - 1.0
    res = engine.process_frame(blank)
    assert engine._recent_corner_dir == 'right'
    rc = engine.get_rc_values(res)
    assert rc['yaw'] > 0
    assert rc['fb'] < 0


def test_lost_hover_auto_rotate_option():
    """ロスト時のホバリングで自動旋回モードの検証"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.active = True
    engine.params.auto_recovery = True
    engine.params.lost_auto_rotate = True

    # ライン検出中からロストへ
    img = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img, (240, 360), (240, 100), (0, 0, 255), 14)
    engine.process_frame(img)

    # 6秒以上ロスト (Phase 4: ロスト確定フェーズ)
    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    engine._last_seen_time = time.time() - 6.5
    res = engine.process_frame(blank)

    assert res.tracking_state == 'searching'
    assert "ホバリング自動旋回中" in res.status_message
    rc = engine.get_rc_values(res)
    assert rc['yaw'] != 0, "自動旋回モードではホバリング中もYaw旋回を継続して探索すること"
    assert rc['fb'] == 0, "ホバリング中なので前進・後退はゼロであること"

    # オプション無効時は停止待機
    engine.params.lost_auto_rotate = False
    res2 = engine.process_frame(blank)
    assert res2.tracking_state == 'lost'
    rc2 = engine.get_rc_values(res2)
    assert rc2['yaw'] == 0
    assert rc2['fb'] == 0


def test_lost_backtrack_mode():
    """非コーナー時の直前位置後退復帰オプションテスト"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"
    engine.active = True
    engine.params.auto_recovery = True
    engine.params.lost_backtrack = True
    engine.params.corner_recovery_back_speed = 20

    # 直線検出
    img = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img, (240, 360), (240, 100), (0, 0, 255), 14)
    engine.process_frame(img)
    assert engine._recent_corner_dir == 'none'

    # ロスト (Phase 2: 1.0秒後)
    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    engine._last_seen_time = time.time() - 1.0
    res = engine.process_frame(blank)

    assert res.tracking_state == 'searching'
    assert "直前位置へ後退中" in res.status_message
    rc = engine.get_rc_values(res)
    assert rc['fb'] == -20, "ロスト前の場所まで後退復帰すること"


def test_corner_forward_speed_configurable():
    """前進(38-64, Def 52)・コーナー(26-30, Def 30)・後退(Def 30)パラメータ範囲と反映の検証"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"
    engine.active = True

    # デフォルト値の検証
    assert engine.params.forward_speed == 52
    assert engine.params.corner_forward_speed == 30
    assert engine.params.corner_recovery_back_speed == 30
    assert engine.params.lost_backtrack is True
    assert engine.params.anti_reverse is True
    assert engine.params.course_direction == "auto"

    img_corner = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_corner, (240, 360), (240, 240), (0, 0, 255), 14)
    cv2.line(img_corner, (240, 240), (400, 240), (0, 0, 255), 14)

    # 1. デフォルト設定 (corner_forward_speed=30)
    res1 = engine.process_frame(img_corner)
    assert res1.is_corner is True
    rc1 = engine.get_rc_values(res1)
    assert rc1['fb'] == 30

    # 2. 手動設定変更 (corner_forward_speed=26)
    engine.set_params({'corner_forward_speed': 26})
    assert engine.params.corner_forward_speed == 26
    res2 = engine.process_frame(img_corner)
    rc2 = engine.get_rc_values(res2)
    assert rc2['fb'] == 26

    # 3. 範囲制限 (forward: 38-64, corner: 26-30) のクランプ検証
    engine.set_params({'corner_forward_speed': 150, 'forward_speed': 100})
    assert engine.params.corner_forward_speed == 30
    assert engine.params.forward_speed == 64
    engine.set_params({'corner_forward_speed': 0, 'forward_speed': 10})
    assert engine.params.corner_forward_speed == 26
    assert engine.params.forward_speed == 38

    # 4. コーナー通過直後の直線追従で前進速度がスタックしないことの検証
    img_straight = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_straight, (240, 360), (240, 100), (0, 0, 255), 14)
    res_straight = engine.process_frame(img_straight)
    assert res_straight.detected is True
    assert res_straight.is_corner is False
    rc_straight = engine.get_rc_values(res_straight)
    assert rc_straight['fb'] > 10, "コーナー後の直線で前進速度が低速ロックしてはいけません"


def test_horizontal_segment_penalty_in_anchor_selection():
    """横向き線分(|angle|>65°)のペナルティによる主アンカー誤選択防止テスト"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    # 画面下部に横線、中央から上部に縦線が存在する画像
    img = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img, (100, 320), (380, 320), (0, 0, 255), 14) # 水平横線 (|angle| ~ 90°)
    cv2.line(img, (240, 340), (240, 100), (0, 0, 255), 14) # 進行方向縦線 (|angle| ~ 0°)

    res = engine.process_frame(img)
    assert res.detected is True
    # アンカーとして縦線が選ばれ、水平角(約90度)に誤誘導されないこと
    assert abs(res.angle_deg) < 45.0, f"アンカーに横線が誤選択されています: angle={res.angle_deg}"


def test_filtered_derivative_anti_oscillation():
    """微小なフレーム間検出ノイズに対するローパスフィルタ・ダンピング制動テスト"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"

    # 微小に左右ジッターするフレームを数回入力
    positions = [240, 246, 237, 244, 239]
    yaw_history = []
    for pos in positions:
        img = np.zeros((360, 480, 3), dtype=np.uint8)
        cv2.line(img, (pos, 360), (pos, 100), (0, 0, 255), 14)
        res = engine.process_frame(img)
        yaw_history.append(res.yaw_value)
        time.sleep(0.033)

    # ジッターに対してYawが極端なサチュレーション(±15度以上の急反転)を起こさず穏やかであること
    for y in yaw_history:
        assert abs(y) <= 10, f"微小ジッターで旋回が暴走しています: yaw={y}"


def test_smooth_speed_under_sharp_turn():
    """急旋回時でも前進速度が失速せず巡航範囲内で滑らかに維持されることの検証"""
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.params.camera_mode = "standard"
    engine.params.forward_speed = 52
    engine.active = True

    # 大きく傾いた斜め線 (急旋回が必要な状況)
    img = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img, (160, 350), (320, 150), (0, 0, 255), 14)

    res = engine.process_frame(img)
    assert res.detected is True
    rc = engine.get_rc_values(res)
    assert rc['fb'] >= 20, f"急旋回時に前進速度が失速しています: fb={rc['fb']}"
    assert rc['fb'] <= 52, "前進速度が巡航速度を超えてはいけません"


def test_gyro_anti_reverse_cw_lock_and_guard():
    """ジャイロ逆走防止: 右回り(CW)自動ロック・維持・左コーナー無視・180度逆走ブロックの検証"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.active = True
    engine.params.anti_reverse = True
    engine.params.course_direction = 'auto'

    img_straight = create_test_image_with_line("straight")
    img_corner_right = create_test_image_with_line("corner_right")
    img_corner_left = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_corner_left, (240, 360), (240, 200), (0, 0, 255), 14)
    cv2.line(img_corner_left, (240, 200), (80, 200), (0, 0, 255), 14)

    # 1. Yaw=0° で直線開始 -> 基準方位 0° ロック
    res0 = engine.process_frame(img_straight, current_yaw=0.0)
    assert res0.expected_yaw_deg == 0.0
    assert res0.locked_direction == 'none'
    assert res0.is_reverse_guard is False

    # 2. 最初の右コーナー検知 -> 右回り(CW)に自動ロック
    res_c = engine.process_frame(img_corner_right, current_yaw=5.0)
    assert res_c.locked_direction == 'cw'
    assert res_c.is_corner is True
    assert res_c.corner_dir == 'right'

    # 3. 右回り維持中に左コーナーが誤検知されても無視されること
    res_l = engine.process_frame(img_corner_left, current_yaw=5.0)
    assert res_l.is_corner is False
    assert res_l.corner_dir == 'none'

    # 4. 正常な右90°旋回 (Yaw=+85°, 2.5秒経過後) -> 期待方位が +90° へ進行し通常追従
    engine._last_edge_advance_time = time.time() - 3.0
    res_edge2 = engine.process_frame(img_straight, current_yaw=85.0)
    assert res_edge2.expected_yaw_deg == 90.0
    assert res_edge2.is_reverse_guard is False
    assert engine.get_rc_values(res_edge2)['fb'] > 0

    # 5. 直後にオーバーシュートして 180° 逆向き (Yaw=-90°, 期待90°から±180°ズレ) -> 逆走防止作動！
    res_rev = engine.process_frame(img_straight, current_yaw=-90.0)
    assert res_rev.is_reverse_guard is True
    assert res_rev.tracking_state == 'reversing_guard'
    rc_rev = engine.get_rc_values(res_rev)
    assert rc_rev['fb'] == 0, "逆走検知時は前進を即時停止すること"
    assert rc_rev['yaw'] != 0, "正規方位へ戻す補正旋回が出力されること"


def test_gyro_anti_reverse_ccw_lock_and_wraparound():
    """ジャイロ逆走防止: 左回り(CCW)自動ロック・維持と±180度境界ラップアラウンド検証"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.active = True
    engine.params.anti_reverse = True
    engine.params.course_direction = 'auto'

    img_straight = create_test_image_with_line("straight")
    img_corner_left = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_corner_left, (240, 360), (240, 200), (0, 0, 255), 14)
    cv2.line(img_corner_left, (240, 200), (80, 200), (0, 0, 255), 14)

    # 1. Yaw=-130° で開始し左コーナー検知 -> CCW 自動ロック
    engine.process_frame(img_straight, current_yaw=-130.0)
    res_c = engine.process_frame(img_corner_left, current_yaw=-135.0)
    assert res_c.locked_direction == 'ccw'

    # 2. 左90°旋回して ±180° を跨ぎ Yaw=+140° (期待 -130° - 90° = +140°) -> 正常更新
    engine._last_edge_advance_time = time.time() - 3.0
    res_wrap = engine.process_frame(img_straight, current_yaw=140.0)
    assert res_wrap.expected_yaw_deg == 140.0
    assert res_wrap.is_reverse_guard is False

    # 3. 逆に右へ回りすぎて Yaw=-150° (期待+140°から+70°右へ逆行) -> 逆走防止作動！
    res_rev = engine.process_frame(img_straight, current_yaw=-150.0)
    assert res_rev.is_reverse_guard is True
    assert engine.get_rc_values(res_rev)['fb'] == 0
    assert engine.get_rc_values(res_rev)['yaw'] < 0, "左回り方向(+140°)へ戻す左旋回指令が出ること"


def test_gyro_anti_reverse_guides_lost_search_direction():
    """ジャイロ周回方向ロック中はラインロスト探索も維持中の周回方向を優先すること"""
    import time
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.active = True
    engine.params.anti_reverse = True
    engine.params.course_direction = 'ccw'
    engine.reset_gyro_heading()

    # 右寄りの線を見た直後にロストしても、CCWロック中なので左(-yaw)へ探索すること
    img_right = np.zeros((360, 480, 3), dtype=np.uint8)
    cv2.line(img_right, (300, 360), (300, 100), (0, 0, 255), 14)
    engine.process_frame(img_right, current_yaw=0.0)

    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    engine._last_seen_time = time.time() - 0.8
    res = engine.process_frame(blank, current_yaw=0.0)
    assert res.tracking_state == 'searching'
    assert engine.get_rc_values(res)['yaw'] < 0, "CCW維持中は左方向へスキャンすること"




