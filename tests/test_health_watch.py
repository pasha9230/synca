"""The outside watchdog (.github/workflows/watch.yml): its check step is run here by bash as GitHub runs it
(bash -eo pipefail), with a fake curl that plays the panel and Telegram."""
from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "watch.yml"

FAKE_CURL = """#!/bin/bash
out=""; url=""; hdr=""; chat=""; args=("$@")
for ((i=0; i<${#args[@]}; i++)); do
  case "${args[$i]}" in
    -o) out=${args[$((i+1))]} ;; -H) hdr=${args[$((i+1))]} ;; chat_id=*) chat=${args[$i]#chat_id=} ;; https://*) url=${args[$i]} ;;
  esac
done
case "$url" in
  *api.telegram.org*) printf '%s\\n' "$*" >> "$FAKE_DIR/telegram.log"
     if [ -f "$FAKE_DIR/tg_code_$chat" ]; then cat "$FAKE_DIR/tg_code_$chat"; else printf '%s' "$(cat "$FAKE_DIR/tg_code")"; fi ;;
  *) [ -f "$FAKE_DIR/down" ] && exit 7
     printf '%s\\n' "$*" > "$FAKE_DIR/panel_args"
     case "$hdr" in @*) cat "${hdr#@}" > "$FAKE_DIR/panel_header" ;; *) rm -f "$FAKE_DIR/panel_header" ;; esac
     printf '%s' "$(cat "$FAKE_DIR/body")" > "$out"; printf '%s' "$(cat "$FAKE_DIR/code")" ;;
esac
"""


def check_script() -> str:
    text = WORKFLOW.read_text(encoding="utf-8")
    block = re.search(r"- name: Проверка панели\n.*?        run: \|\n(.*?)\n\n      - name:", text, re.S).group(1)
    return "\n".join(line[10:] for line in block.splitlines()) + "\n"


@pytest.fixture
def watch(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    curl = bindir / "curl"
    curl.write_text(FAKE_CURL)
    curl.chmod(curl.stat().st_mode | stat.S_IEXEC)
    script = tmp_path / "check.sh"
    script.write_text(check_script())
    work = tmp_path / "work"
    work.mkdir()

    def run(code="200", body="ok\n", secrets=True, down=False, tg="200", now_shift=0, chat="42", key="", chat2=""):
        (tmp_path / "code").write_text(code)
        (tmp_path / "body").write_text(body)
        (tmp_path / "tg_code").write_text(tg)
        down_flag = tmp_path / "down"
        if down:
            down_flag.write_text("")
        elif down_flag.exists():
            down_flag.unlink()
        state = work / "watch-state" / "state"
        if now_shift and state.exists():                               # the hour passes: the last alert is moved back in time
            text = state.read_text()
            stamp = re.search(r"alerted=(\d+)", text).group(1)
            if stamp != "0":
                state.write_text(text.replace("alerted=" + stamp, "alerted=%d" % (int(stamp) - now_shift)))
        output = tmp_path / "github_output"
        output.write_text("")
        env = dict(os.environ, PATH="%s:%s" % (bindir, os.environ["PATH"]), FAKE_DIR=str(tmp_path), GITHUB_OUTPUT=str(output),
                   URL="https://panel.example.com/health", REPEAT_SECONDS="3600",
                   TG_BOT_TOKEN="123:tok" if secrets else "", TG_CHAT_ID=chat if secrets else "", TG_CHAT_ID_2=chat2, HEALTH_KEY=key)
        done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=str(work), env=env,
                              capture_output=True, text=True, timeout=30)
        log = tmp_path / "telegram.log"
        sent = log.read_text().splitlines() if log.exists() else []
        if log.exists():
            log.unlink()
        return done.returncode, done.stdout + done.stderr, sent, "changed=true" in output.read_text()

    return run


def test_all_fine_sends_nothing_and_stores_nothing(watch):
    code, out, sent, changed = watch()
    assert (code, sent, changed) == (0, [], False) and "в порядке" in out


def test_a_failure_is_told_once_an_hour_and_the_recovery_once(watch):
    code, out, sent, changed = watch(code="503", body="fail cycle chats\n")
    assert code == 0 and changed and len(sent) == 1
    assert "цикл не запускался больше 2 часов" in sent[0] and "чаты Авито не читались" in sent[0]
    assert watch(code="503", body="fail cycle\n")[2] == []                     # within the hour: quiet
    code, out, sent, changed = watch(code="503", body="fail cycle\n", now_shift=3601)
    assert len(sent) == 1 and changed                                         # an hour later: told again
    code, out, sent, changed = watch()
    assert len(sent) == 1 and "снова в порядке" in sent[0] and changed
    assert watch()[2] == []


def test_stale_feed_is_named_in_the_outside_alert(watch):
    code, out, sent, changed = watch(code="503", body="fail feed\n")
    assert code == 0 and changed and len(sent) == 1
    assert "публичный фид не обновлялся больше 3 часов" in sent[0]


def test_no_answer_at_all_is_a_failure(watch):
    code, out, sent, changed = watch(down=True)
    assert code == 0 and len(sent) == 1 and "панель не отвечает" in sent[0]


def test_an_odd_page_is_a_failure_and_its_text_is_not_repeated(watch):
    code, out, sent, changed = watch(code="200", body="<html>login $(id)</html>")
    assert len(sent) == 1 and "панель не отвечает (код 200)" in sent[0] and "html" not in sent[0]


def test_without_secrets_only_a_warning_and_the_run_stays_green(watch):
    code, out, sent, changed = watch(code="503", body="fail db\n", secrets=False)
    assert code == 0 and sent == [] and "::warning::Секреты TG_BOT_TOKEN" in out


def test_telegram_refusing_makes_the_run_red_and_it_is_tried_again(watch):
    code, out, sent, changed = watch(code="503", body="fail db\n", tg="401")
    assert code != 0 and len(sent) == 1 and "Telegram не принял" in out
    assert len(watch(code="503", body="fail db\n")[2]) == 1                   # nothing was stored: the next run tells it


def test_a_flapping_panel_is_not_told_more_than_once_an_hour(watch):
    assert len(watch(code="503", body="fail chats\n")[2]) == 1                # told
    assert "снова в порядке" in watch()[2][0]                                 # recovered: told once
    assert watch(code="503", body="fail chats\n")[2] == []                    # fails again within the hour: quiet
    assert watch()[2] == []                                                   # nothing was told about it, so no recovery message
    assert len(watch(code="503", body="fail chats\n", now_shift=3601)[2]) == 1


def test_without_the_key_the_panel_s_bare_fail_is_a_general_text(watch):
    code, out, sent, changed = watch(code="503", body="fail\n")
    assert code == 0 and len(sent) == 1 and "панель сообщила о сбое" in sent[0] and "не отвечает" not in sent[0]


def test_the_key_goes_in_a_header_file_never_in_the_command_line(watch, tmp_path):
    code, out, sent, changed = watch(code="503", body="fail chats\n", key="s3cret-key")
    assert len(sent) == 1 and "чаты Авито не читались" in sent[0]
    assert (tmp_path / "panel_header").read_text() == "X-Health-Key: s3cret-key\n"
    assert "s3cret-key" not in (tmp_path / "panel_args").read_text() and "s3cret-key" not in out
    assert not list((tmp_path / "work").glob("*.hdr"))                         # the header file does not stay
    watch()
    assert not (tmp_path / "panel_header").exists()                            # no key: no header at all
    assert watch()[0] == 0


def test_several_chats_each_get_the_message(watch):
    code, out, sent, changed = watch(code="503", body="fail db\n", chat="42, -100777")
    assert code == 0 and len(sent) == 2
    assert any("chat_id=42 " in line for line in sent) and any("chat_id=-100777 " in line for line in sent)
    code, out, sent, changed = watch(chat="42\n-100777\n")
    assert len(sent) == 2 and all("снова в порядке" in line for line in sent)


def test_one_chat_refusing_is_a_warning_when_another_took_it(watch, tmp_path):
    (tmp_path / "tg_code_-100777").write_text("400")
    code, out, sent, changed = watch(code="503", body="fail db\n", chat="42,-100777")
    assert code == 0 and changed and len(sent) == 2 and "у части получателей (код 400)" in out
    assert watch(code="503", body="fail db\n", chat="42,-100777")[2] == []    # handled: not repeated within the hour


def test_all_chats_refusing_makes_the_run_red(watch):
    code, out, sent, changed = watch(code="503", body="fail db\n", chat="42,43", tg="401")
    assert code != 0 and len(sent) == 2 and "Telegram не принял сообщение (код 401 401)" in out


def test_a_second_secret_adds_recipients_without_touching_the_first(watch):
    """TG_CHAT_ID_2: the owner is added without reading or rewriting TG_CHAT_ID (a secret cannot be read back)."""
    code, out, sent, changed = watch(code="503", body="fail db\n", chat="42", chat2="777")
    assert code == 0 and len(sent) == 2
    assert any("chat_id=42 " in line for line in sent) and any("chat_id=777 " in line for line in sent)
    code, out, sent, changed = watch(chat="42", chat2="777")                       # recovery: once each, not doubled
    assert len(sent) == 2 and all("снова в порядке" in line for line in sent)
