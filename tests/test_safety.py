"""
安全性・フェイルセーフ・緊急停止に関するテストスイート
"""

import pytest
import numpy as np
from fastapi.testclient import TestClient

from src.server.app import app, app_state
from src.linetrace.algorithm import LineTraceAlgorithm
from src.linetrace.engine import LineTraceEngine, LineTraceParams
from src.tello.udp_controller import TelloUDPController


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_emergency_stops_linetrace_and_rc(client):
    """
    安全性テスト 1: 緊急停止 (REST API)
    LineTrace実行中に緊急停止が発令された場合、
    LineTraceが即時停止(active=False)し、飛行フラグが解除されること。
    """
    tello = app_state['tello']
    lt = app_state['linetrace']

    # 疑似的に接続・飛行・LineTrace稼働状態にする
    tello.is_connected = True
    tello.is_flying = True
    lt.active = True
    tello.rc_active = True
    tello.set_rc(10, 20, 0, 30)

    # 緊急停止を実行
    resp = client.post("/api/emergency")
    assert resp.status_code == 200
    assert resp.json()["success"] is True

    # 安全状態の検証
    assert lt.active is False, "緊急停止後にLineTraceが有効なままです"
    assert tello.is_flying is False, "緊急停止後にis_flyingがTrueのままです"
    assert tello.rc_active is False, "緊急停止後にRC制御ループが動作したままです"
    assert tello._rc_values == {'lr': 0, 'fb': 0, 'ud': 0, 'yaw': 0}, "RC値がクリアされていません"


def test_land_stops_linetrace_and_rc(client):
    """
    安全性テスト 2: 着陸要求時のLineTrace停止
    LineTrace中に着陸コマンドが送られた場合、
    LineTraceが即時停止し、RC値がゼロリセットされること。
    """
    tello = app_state['tello']
    lt = app_state['linetrace']

    tello.is_connected = True
    tello.is_flying = True
    lt.active = True
    tello.rc_active = True
    tello.set_rc(0, 15, 0, 10)

    # 着陸要求
    # UDP未接続なのでsend_commandはNoneを返すが、前処理でlt.activeがFalseになることを確認
    resp = client.post("/api/land")
    assert lt.active is False, "着陸要求時にLineTraceが停止していません"
    assert tello.rc_active is False, "着陸要求時にRC制御が停止していません"


def test_line_loss_failsafe_stops_drone():
    """
    安全性テスト 3: ラインロスト(見失い)時の即時停止(ホバリング)
    ラインが検出されないフレームが入力された場合、
    前進速度および旋回・横移動がすべてゼロクリアされ、その場でホバリング静止すること。
    """
    engine = LineTraceEngine()
    engine.apply_preset('red')
    engine.active = True

    # ラインが全くない真っ黒な画像
    blank_frame = np.zeros((360, 480, 3), dtype=np.uint8)
    result = engine.process_frame(blank_frame)

    assert result.detected is False
    # RC制御値の確認
    rc = engine.get_rc_values(result)
    assert rc['fb'] == 0, "ライン見失い時に前進速度がゼロになっていません (暴走リスク)"
    assert rc['lr'] == 0, "ライン見失い時に横移動値が残っています"
    assert rc['yaw'] == 0, "ライン見失い時に旋回値が残っています"


def test_rc_values_strict_clamp():
    """
    安全性テスト 4: RC値・リミッタの厳格なクランプ
    過大な指令値や異常値が指定された場合でも、
    Tello SDK許容範囲 (-100〜100) および 設定リミッタ (yaw_limit等) を厳守すること。
    """
    tello = TelloUDPController()

    # 許容外の極端な値
    tello.set_rc(lr=999, fb=-888, ud=150, yaw=-300)
    assert tello._rc_values['lr'] == 100
    assert tello._rc_values['fb'] == -100
    assert tello._rc_values['ud'] == 100
    assert tello._rc_values['yaw'] == -100

    # LineTrace側でのYaw制限
    params = LineTraceParams(yaw_limit=45.0, deadzone=10.0)
    # 極端に右にズレたオフセット
    info = {}
    LineTraceAlgorithm._calc_rc_controls(info, params, is_downward=False, offset_dx=500.0, target_angle=80.0, is_corner=False, corner_dir='none')
    assert abs(info['yaw_value']) <= 45, f"yaw_value {info['yaw_value']} が yaw_limit (45) を超えています"


def test_corner_slowdown_safety():
    """
    安全性テスト 5: 直角コーナーでの速度制御 (設定値 corner_forward_speed の適用)
    直角コーナーを検出した際、手動設定されたコーナー速度 (26〜30) が反映され、
    通常前進速度 (Def: 52) から減速してコースアウトを抑制すること。
    """
    params = LineTraceParams(forward_speed=52, corner_forward_speed=30, yaw_limit=35.0)

    # 直角コーナー判定時
    info = {}
    LineTraceAlgorithm._calc_rc_controls(
        info, params, is_downward=False,
        offset_dx=0.0, target_angle=0.0,
        is_corner=True, corner_dir='right'
    )

    assert info['forward_speed'] == 30, "直角コーナー検出時に設定されたコーナー前進速度が適用されていません"
    assert info['forward_speed'] < params.forward_speed, "通常巡航速度から減速されていません"
    assert info['yaw_value'] > 0, "右コーナーに対して右旋回が指示されていません"


def test_disconnect_triggers_safety_cleanup():
    """
    安全性テスト 6: 切断時の安全着陸・停止処理
    飛行中(is_flying=True)のまま切断された場合、
    RC制御が停止され、ソケットがクローズされること。
    """
    tello = TelloUDPController()
    tello.is_connected = True
    tello.is_flying = False  # ユニットテストのためソケット送信なしでテスト
    tello.rc_active = True

    tello.disconnect()

    assert tello.is_connected is False
    assert tello.rc_active is False
    assert tello.is_flying is False
    assert tello.sock is None


def test_corrupted_image_crash_resilience():
    """
    安全性テスト 7: 異常画像・極小画像入力時のクラッシュ耐性
    破損フレームや1x1画像、極端なパラメータが与えられても
    プロセスがクラッシュせず安全に未検出(detected=False)で復帰すること。
    """
    engine = LineTraceEngine()
    engine.params.gaussian_ksize = 999  # 巨大なカーネルサイズ

    # 1. None入力
    res1 = engine.process_frame(None)
    assert res1.detected is False

    # 2. 1x1極小画像
    tiny = np.zeros((1, 1, 3), dtype=np.uint8)
    res2 = engine.process_frame(tiny)
    assert res2.detected is False

    # 3. 0要素配列
    empty = np.array([], dtype=np.uint8)
    res3 = engine.process_frame(empty)
    assert res3.detected is False


def test_path_traversal_prevention(client):
    """
    安全性テスト 8: パストラバーサル・不正ファイルアクセス防御
    不適切なファイル名形式やディレクトリトラバーサル試行を確実に拒絶すること。
    """
    # ディレクトリトラバーサル (FastAPI/Starletteのルーティング段階または正規表現で400/404)
    resp = client.get("/api/logs/..%2F..%2Fwindows%2Fsystem32%2Fcmd.exe")
    assert resp.status_code in (400, 404)

    # 許可されていない拡張子
    resp2 = client.get("/api/logs/secret.txt")
    assert resp2.status_code == 400

    # 命名規則違反のCSV
    resp3 = client.get("/api/logs/malicious_payload.csv")
    assert resp3.status_code == 400


def test_logger_rapid_restarts(tmp_path):
    """
    安全性テスト 9: ロガー連続起動・停止のスレッド安全性
    短時間に start_session / stop_session を連続実行しても
    スレッドデッドロックやファイル競合破損が発生しないこと。
    """
    from src.tello.logger import FlightLogger
    log_dir = str(tmp_path / "rapid_logs")
    fl = FlightLogger(log_dir=log_dir)

    for _ in range(5):
        fl.start_session()
        fl.update_telemetry({'battery': 99})
        fl._record_row()
        fl.stop_session()

    assert len(fl.list_logs()) == 5


def test_takeoff_ensures_command_mode():
    """
    安全性テスト 10: 離陸時に確実に command (SDKモード) が先行送信されること
    Telloが15秒アイドルでSDKモードから抜けても、離陸前に自動でcommandが再送される。
    """
    tello = TelloUDPController()
    sent_commands = []

    def mock_send_command(cmd, timeout=7.0):
        sent_commands.append(cmd)
        return 'ok'

    tello.is_connected = True
    tello.send_command = mock_send_command

    result = tello.takeoff()
    assert result is True
    assert 'command' in sent_commands
    assert 'takeoff' in sent_commands
    # command が takeoff より先に送信されていること
    assert sent_commands.index('command') < sent_commands.index('takeoff')
    # 離陸後に高度30cmへ自動降下コマンド(down 50)が送信されていること
    assert 'down 50' in sent_commands
    assert sent_commands.index('takeoff') < sent_commands.index('down 50')
    assert tello.is_flying is True


def test_takeoff_auto_altitude_30cm_with_telemetry():
    """
    安全性テスト 10b: テレメトリ高度(ToF)に応じた離陸後の30cm自動高度調整
    """
    tello = TelloUDPController()
    sent_commands = []
    tello.is_connected = True
    tello.send_command = lambda cmd, timeout=7.0: (sent_commands.append(cmd), 'ok')[1]

    # 1. ToF=90cm の場合 -> down 60
    tello.status['tof'] = 90
    assert tello.takeoff() is True
    assert 'down 60' in sent_commands

    # 2. 既に 35cm の場合 (差が20cm未満) -> 余計な上下移動を送らない
    sent_commands.clear()
    assert tello.adjust_altitude_to(30, current_height_cm=35) is True
    assert sent_commands == []

    # 3. 10cm の場合 -> up 20
    sent_commands.clear()
    assert tello.adjust_altitude_to(30, current_height_cm=10) is True
    assert sent_commands == ['up 20']


def test_disconnect_nonblocking_instant_on_battery_depletion():
    """
    安全性テスト 11: バッテリー切れ・電源断時でも disconnect がブロックせず即座に完了すること
    is_flying=True の状態でも、タイムアウトで何秒も停止せず即座にローカルリソースを解放する。
    """
    import time
    tello = TelloUDPController()
    tello.is_connected = True
    tello.is_flying = True
    tello.rc_active = True

    start_t = time.time()
    success = tello.disconnect(force=True)
    elapsed = time.time() - start_t

    assert success is True
    assert elapsed < 0.2, f"切断処理に {elapsed:.3f}秒 かかりました (フリーズ防止要件: <0.2秒)"
    assert tello.is_connected is False
    assert tello.is_flying is False
    assert tello.rc_active is False
    assert tello.sock is None


def test_state_receiver_heartbeat_timeout():
    """
    安全性テスト 12: テレメトリ途絶（バッテリー切れ等）を検知するハートビート判定
    """
    import time
    from src.tello.state_receiver import TelloStateReceiver
    recv = TelloStateReceiver()
    recv._running = True

    # 受信履歴がない場合は alive でない
    assert recv.is_alive(timeout=3.5) is False

    # パケット受信シミュレーション
    recv.last_packet_time = time.time()
    assert recv.is_alive(timeout=3.5) is True

    # 4秒前のパケット（途絶状態）
    recv.last_packet_time = time.time() - 4.0
    assert recv.is_alive(timeout=3.5) is False

