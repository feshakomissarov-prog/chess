"""Capture the production puzzle page with a native Windows Qt window and demo data."""

from __future__ import annotations

import os
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

import chess
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from chess_coach.diagnostics import shutdown_logging
from chess_coach.lichess.puzzle_training import normalize_api_puzzle
from chess_coach.window import MainWindow


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="backslashreplace")
    output = Path(os.environ.get("CC_PUZZLE_VISUAL_OUTPUT", "visual-evidence/puzzle-training"))
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cc-puzzle-capture-",
                                     ignore_cleanup_errors=True) as local_data:
        os.environ["LOCALAPPDATA"] = local_data
        app = QApplication([])
        assert app.platformName() == "windows", f"Expected native Windows Qt, got {app.platformName()}"
        window = MainWindow(offline_mode=True)
        window.show_puzzle_training()
        window.show()
        app.processEvents()
        page = window._puzzle_training_page
        assert page is not None

        def wait_for(predicate) -> None:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                app.processEvents()
                if predicate():
                    return
                QTest.qWait(30)
            raise AssertionError(
                f"Qt training state did not settle: status={page.status.text()!r}, "
                f"account={page.account_id!r}, "
                f"puzzle={getattr(page.state.puzzle, 'puzzle_id', None)!r}")

        def settle_account_reads() -> None:
            request_ids = set(window._puzzle_history_callbacks)
            wait_for(lambda: all(request_id not in window._puzzle_history_callbacks
                                 for request_id in request_ids))

        settle_account_reads()
        payload = {
            "game": {"id": "visual-fixture", "pgn": "1. e4 e5 2. Nf3"},
            "puzzle": {"id": "PZ42", "initialPly": 2, "lastMove": "g1f3",
                       "solution": ["d7d5"], "themes": ["fork", "middlegame"],
                       "rating": 1620, "plays": 910},
        }
        page.load_puzzle(normalize_api_puzzle(payload), payload, source="lichess")
        page.status.setText("Найдите лучший ход · визуальный fixture")
        now_ms = int(time.time() * 1000)
        page.set_recent_history([
            {"puzzle_id": f"VIS-{index}", "result": result,
             "created_at_ms": now_ms - index * 86_400_000,
             "source": "lichess" if index % 2 == 0 else "local",
             "win": result == "success", "solved": result == "success",
             "mistakes": 1 if result == "mistake" else 0,
             "themes": [theme]}
            for index, (result, theme) in enumerate((
                ("success", "fork"), ("mistake", "pin"), ("hinted", "middlegame"),
                ("success", "endgame"), ("revealed", "mateIn2"),
                ("skipped", "discoveredAttack"), ("success", "rookEndgame"),
                ("hinted", "hangingPiece")), start=1)
        ], local_count=14,
           official_rating=1850, rating_date="2026-11-19",
           official_rating_loaded=True,
           local_stats={"attempts": 14, "solved": 9, "success_percent": 64.3},
           theme_stats={"attempts": 4, "solved": 3, "success_percent": 75.0},
           practice_rating={"rating": 1600, "rated_attempts": 6})
        app.processEvents()
        size_text = os.environ.get("CC_PUZZLE_VISUAL_SIZE", "1672x941")
        width, height = (int(part) for part in size_text.lower().split("x", 1))
        window.resize(width, height)
        QTest.qWait(200)
        assert window.isVisible()
        assert window.width() <= width and window.height() <= height
        assert page.board.isVisible() and page.fetch.isVisible() and page.hint.isVisible()
        physical_board_side = min(page.board.width(), page.board.height()) * page.board.devicePixelRatioF()
        if physical_board_side < 320:
            def size_pair(size) -> tuple[int, int]:
                return size.width(), size.height()

            def describe_widget(widget) -> dict:
                layout = widget.layout()
                return {
                    "class": type(widget).__name__,
                    "name": widget.objectName(),
                    "geometry": widget.geometry().getRect(),
                    "size_hint": size_pair(widget.sizeHint()),
                    "minimum_size": size_pair(widget.minimumSize()),
                    "maximum_size": size_pair(widget.maximumSize()),
                    "visible": widget.isVisible(),
                    "layout": ({
                        "class": type(layout).__name__,
                        "geometry": layout.geometry().getRect(),
                        "size_hint": size_pair(layout.sizeHint()),
                        "minimum_size": size_pair(layout.minimumSize()),
                        "contents_margins": layout.getContentsMargins(),
                        "spacing": layout.spacing(),
                        "items": [
                            {
                                "class": type(item.widget()).__name__
                                if item.widget() is not None else None,
                                "name": item.widget().objectName()
                                if item.widget() is not None else None,
                                "geometry": item.geometry().getRect(),
                                "size_hint": size_pair(item.sizeHint()),
                                "minimum_size": size_pair(item.minimumSize()),
                            }
                            for index in range(layout.count())
                            if (item := layout.itemAt(index)) is not None
                        ],
                    } if layout is not None else None),
                }

            geometry_chain = []
            current = page.board
            while current is not None:
                geometry_chain.append(describe_widget(current))
                current = current.parentWidget()
            screen = window.screen()
            print("COMPACT_PUZZLE_GEOMETRY=" + json.dumps({
                "requested_size": [width, height],
                "device_pixel_ratio": page.board.devicePixelRatioF(),
                "physical_board_side": physical_board_side,
                "screen_geometry": screen.geometry().getRect() if screen else None,
                "screen_available_geometry": (
                    screen.availableGeometry().getRect() if screen else None),
                "widget_chain": geometry_chain,
            }, ensure_ascii=False), flush=True)
        assert physical_board_side >= 320, (
            f"Puzzle board is too small: {page.board.width()}x{page.board.height()} logical, "
            f"DPR={page.board.devicePixelRatioF():.2f}, {physical_board_side:.0f} physical"
        )
        for widget in (page.fetch, page.hint, page.reveal, page.repeat, page.next):
            rect = widget.rect().translated(widget.mapTo(window, QPoint(0, 0)))
            assert window.rect().contains(rect), (
                f"{widget.objectName() or widget.text()} outside window: {rect.getRect()}"
            )

        def save(name: str) -> None:
            # Visibility/text changes can invalidate a Qt grid without causing
            # a resize event. Let the native layout settle before measuring
            # controls or capturing the frame.
            app.processEvents()
            page._controls_layout.activate()
            app.processEvents()
            assert page.training_mode_button.isVisible()
            assert page.rated_mode_button.isVisible()
            mode_rectangles = []
            for widget in (page.training_mode_button, page.rated_mode_button,
                           page.fetch, page.hint, page.reveal, page.repeat, page.next):
                assert widget.isVisible(), f"{widget.accessibleName() or widget.text()} is hidden at {size_text}"
                rect = widget.rect().translated(widget.mapTo(window, QPoint(0, 0)))
                assert window.rect().contains(rect), (
                    f"{widget.accessibleName() or widget.text()} outside window: {rect.getRect()}"
                )
                if widget in (page.training_mode_button, page.rated_mode_button):
                    mode_rectangles.append(rect)
            assert not mode_rectangles[0].intersects(mode_rectangles[1]), (
                f"Training mode buttons overlap at {size_text}: "
                f"{mode_rectangles[0].getRect()} / {mode_rectangles[1].getRect()}"
            )
            for button in (page.hint, page.reveal, page.repeat, page.retry_save, page.next):
                if button.isVisible():
                    assert button.height() >= 30, (
                        f"Action target is too short at {size_text}: "
                        f"{button.text()} height={button.height()}"
                    )
                    assert button.width() >= button.sizeHint().width(), (
                        f"Button text may be clipped at {size_text}: "
                        f"{button.text()} width={button.width()} "
                        f"required={button.sizeHint().width()}"
                    )
            QCursor.setPos(window.mapToGlobal(QPoint(width + 20, height + 20)))
            QTest.qWait(80)
            image = window.grab().toImage()
            assert not image.isNull()
            path = output / f"{size_text}-{name}.png"
            assert image.save(str(path))
            print(f"{path.name}: {image.width()}x{image.height()} physical Qt pixels; "
                  f"DPR={image.devicePixelRatio()}")

        save("ready")

        # The background next-puzzle error is deliberately non-blocking: show
        # its real status treatment over the loaded task and verify that the
        # current move controls remain available at each native DPI scale.
        actionable_puzzle_id = page.state.puzzle.puzzle_id
        actionable_fen = page.state.board.fen()
        page.network_status.setText(
            "Следующая задача недоступна · проверьте разрешение")
        assert page._allow_submit and page.board._interaction_enabled
        assert page.state.puzzle.puzzle_id == actionable_puzzle_id
        assert page.state.board.fen() == actionable_fen
        save("prefetch-error-current-task-actionable")
        (output / f"{size_text}-prefetch-error-trace.json").write_text(
            json.dumps({
                "puzzle_id": actionable_puzzle_id,
                "fen": actionable_fen,
                "account_id": page._session_account_id,
                "generation": window._puzzle_training_generation,
                "board_enabled": bool(page.board._interaction_enabled),
                "allow_submit": bool(page._allow_submit),
                "attempt_id": None,
                "credential_material_recorded": False,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        page.network_status.clear()

        page.set_accounts([{"account_id": "local", "username": "Локальный профиль"},
                           {"account_id": "lichess:visual-b", "username": "Профиль B"}], "local")
        original_list_accounts = window.game_repository.list_puzzle_accounts
        account_read_started = threading.Event()
        release_account_read = threading.Event()

        def delayed_list_accounts():
            rows = original_list_accounts()
            account_read_started.set()
            if not release_account_read.wait(5):
                raise TimeoutError("visual account-read gate was not released")
            return rows

        window.game_repository.list_puzzle_accounts = delayed_list_accounts
        account_index = page.account_selector.findData("lichess:visual-b")
        assert account_index >= 0
        had_active_attempt = page._has_active_attempt()
        exit_prompt_results: list[str] = []

        def accept_active_attempt_exit() -> None:
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, QMessageBox):
                exit_prompt_results.append("no modal" if dialog is None else
                                           f"unexpected modal: {type(dialog).__name__}")
                return
            accept_button = dialog.button(QMessageBox.StandardButton.Yes)
            if accept_button is None:
                exit_prompt_results.append("attempt-exit dialog has no Yes button")
                return
            QTest.mouseClick(accept_button, Qt.MouseButton.LeftButton)
            exit_prompt_results.append("accepted")

        QTimer.singleShot(0, accept_active_attempt_exit)
        page.account_selector.setCurrentIndex(account_index)
        app.processEvents()
        assert page.account_selector.currentData() == "lichess:visual-b"
        assert len(exit_prompt_results) == 1, (
            f"Account change confirmation did not finish: {exit_prompt_results!r}")
        assert exit_prompt_results[0] == ("accepted" if had_active_attempt else "no modal"), (
            f"Unexpected attempt-exit confirmation result: {exit_prompt_results!r}; "
            f"active_attempt={had_active_attempt}")
        wait_for(account_read_started.is_set)
        if ("1850" in page.metrics.text() or "1600" in page.practice_rating.text()
                or "14" in page.metrics.text()):
            raise AssertionError("Previous account metrics remained visible during scoped loading")
        save("account-switch-loading")
        release_account_read.set()
        settle_account_reads()
        window.game_repository.list_puzzle_accounts = original_list_accounts
        save("account-switch")
        page.account_selector.setCurrentIndex(page.account_selector.findData("local"))
        app.processEvents()
        settle_account_reads()

        failed = {"attempt_id": "visual-save-failure", "session_id": page._session_id,
                  "account_id": page._session_account_id, "puzzle_id": page._session_puzzle_id}
        page._pending_attempt_saves[failed["attempt_id"]] = failed
        page._attempt_save_completed(failed["attempt_id"], False, {}, "OperationalError")
        save("save-error")

        page._pending_attempt_saves.pop(failed["attempt_id"], None)
        page.retry_save.hide()
        page.set_authorization_needed(True)
        page.set_message("Для новых задач требуется разрешение puzzle:read."
                         " Сохранённые задачи доступны офлайн.")
        save("oauth-consent")
        page.set_authorization_needed(False)

        def fixture(puzzle_id: str) -> dict:
            return {"game": {"id": f"visual-{puzzle_id}", "pgn": "1. e4 e5 2. Nf3"},
                    "puzzle": {"id": puzzle_id, "initialPly": 2, "lastMove": "g1f3",
                               "solution": ["d7d5"], "themes": ["fork"],
                               "rating": 1500, "plays": 12}}

        for index, puzzle_id in enumerate(("NEXT-A", "NEXT-B", "NEXT-C", "OLD-101")):
            cached_payload = fixture(puzzle_id)
            window.game_repository.cache_training_puzzle(
                "local", puzzle_id, json.dumps(cached_payload))
            with window.game_repository._connection() as db:
                db.execute("UPDATE local_puzzle_cache SET cached_at_ms=? "
                           "WHERE account_id=? AND puzzle_id=?",
                           (4000 - index * 1000, "local", puzzle_id))

        page.source.setCurrentIndex(page.source.findData("saved"))
        window._request_local_training_puzzle(page, "saved", "")
        wait_for(lambda: page.state.puzzle is not None and
                 page.state.puzzle.puzzle_id.startswith("NEXT-"))
        first_local_id = page.state.puzzle.puzzle_id
        window._request_local_training_puzzle(page, "saved", "")
        wait_for(lambda: page.state.puzzle is not None and
                 page.state.puzzle.puzzle_id != first_local_id)
        assert page.state.puzzle.puzzle_id != first_local_id
        save("local-next")

        window._request_local_training_puzzle(
            page, "replay", "", puzzle_id="OLD-101", source_hint="local")
        wait_for(lambda: page.state.puzzle is not None and
                 page.state.puzzle.puzzle_id == "OLD-101")
        assert page.state.puzzle.puzzle_id == "OLD-101"
        save("old-history-replay")
        center = page.board._square_center
        start = center(chess.F3).toPoint()
        end = center(chess.D5).toPoint()
        QTest.mousePress(page.board, Qt.MouseButton.RightButton, pos=start)
        QTest.mouseMove(page.board, end, 100)
        QTest.mouseRelease(page.board, Qt.MouseButton.RightButton, pos=end)
        QTest.mouseClick(page.board, Qt.MouseButton.RightButton, pos=center(chess.E4).toPoint())
        assert page.board._annotation_arrows and page.board._annotation_squares
        save("user-marks")

        # Replays are intentionally read-only. Load the explicit visual
        # attempt as a new online-source session before checking save/ack UI.
        page.load_puzzle(normalize_api_puzzle(payload), payload, source="lichess",
                         rating_eligible=False)
        page.board.move_intent.emit(chess.Move.from_uci("d7d5"))
        assert page.state.status.value == "success"
        save("solved")
        wait_for(lambda: page.persistence_status.text().startswith("✓ Сохранено в SQLite"))
        timing = {
            "synthetic_visual_fixture": True,
            "input_to_first_paint_ms": round(page._input_feedback_ms[-1], 2)
            if page._input_feedback_ms else None,
            "sqlite_commit_ms": page._db_commit_ms,
        }
        (output / "puzzle-timing.json").write_text(
            json.dumps(timing, ensure_ascii=False, indent=2), encoding="utf-8")
        print("TIMING " + json.dumps(timing, ensure_ascii=False))

        page.load_puzzle(normalize_api_puzzle(payload), payload, source="lichess")
        page.board.move_intent.emit(chess.Move.from_uci("d7d6"))
        assert page.state.status.value == "mistake_retry"
        page._hint()
        save("mistake-hint")

        page.load_puzzle(normalize_api_puzzle(payload), payload, source="lichess")
        page._hint()
        page.board.move_intent.emit(chess.Move.from_uci("d7d5"))
        assert page.state.status.value == "success"
        save("solved-after-hint")

        prepared_payload = fixture("NEXT-PREPARED")
        page.account_id = "lichess:visual-b"
        page._next_requested_at = time.perf_counter()
        page.set_prepared_puzzle(
            page.account_id, page.selected_theme(),
            str(page.difficulty.currentData() or "normal"),
            normalize_api_puzzle(prepared_payload), prepared_payload,
            {"rating_eligible": True, "live_get_ms": 1200.0})
        page._next()
        assert page.state.puzzle.puzzle_id == "NEXT-PREPARED"
        save("prepared-next")
        timing["prepared_next_visible_ms"] = page._prepared_next_ms
        (output / "puzzle-timing.json").write_text(
            json.dumps(timing, ensure_ascii=False, indent=2), encoding="utf-8")
        print("TIMING " + json.dumps(timing, ensure_ascii=False))

        page.close()
        window.close()
        app.processEvents()
        shutdown_logging()


if __name__ == "__main__":
    main()
