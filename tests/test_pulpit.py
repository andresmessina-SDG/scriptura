"""A connected phone: who may see it, and what a press does."""
import datetime
import json
import re
import socket
import zlib

import pytest

import pulpit
import qr
import slide_items
import slides
from tests import test_order_window

win = test_order_window.win


@pytest.fixture
def phone(win):
    """The leader's window on three slides, and a phone that has joined."""
    win.items = [slide_items.text_item(w) for w in ('One', 'Two', 'Three')]
    win.items[0]['note'] = 'Smile'
    win._commit()
    win._show.go(0, 0)

    def ask(method, path, **said):
        status, _kind, body = win.pulpit.answer(method, path, 'phone', **said)
        return status, json.loads(body) if body[:1] == b'{' else body
    ask.key = ask('POST', '/join', code=win.pulpit.code)[1]['key']
    ask.pulpit = win.pulpit
    return ask


def _live(win, monkeypatch, on=True):
    monkeypatch.setattr(win._control, 'live', on)


def test_a_phone_sees_the_slides_the_notes_and_the_clock(phone, win):
    status, now = phone('GET', '/now', key=phone.key)
    assert status == 200 and now['notes'].startswith('Smile')
    assert re.fullmatch(r'\d\d:\d\d', now['clock'])
    win._control.began = (datetime.datetime.now()
                          - datetime.timedelta(minutes=5, seconds=5))
    later = phone('GET', '/now', key=phone.key)[1]['clock']
    assert re.fullmatch(r'\d\d:\d\d · 5 minutes since you began', later)
    assert now['slide'] != now['coming']
    for name in (now['slide'], now['coming']):
        status, blob = phone('GET', f'/slide/{name}', key=phone.key)
        assert status == 200 and blob.startswith(b'\x89PNG')
    win._show.toggle_blank('black')
    assert phone('GET', '/now', key=phone.key)[1]['blank'] == 'Black screen'


@pytest.mark.parametrize('method, path', [
    ('GET', '/now'), ('POST', '/next'), ('POST', '/back'),
    ('GET', '/slide/00000000')])
@pytest.mark.parametrize('key', ['', 'guess'])
def test_nothing_without_the_code(phone, win, method, path, key):
    phone.pulpit.may_turn = True
    assert phone(method, path, key=key) == (401, {})
    assert win._show.item == 0


def test_five_wrong_codes_and_the_phone_is_refused(phone):
    wrong = f'{(int(phone.pulpit.code) + 1) % 10 ** 6:06d}'
    assert [phone('POST', '/join', code=c)[0]
            for c in [wrong, '', 'é', wrong, wrong, wrong]] == [403] * 5 + [429]
    assert phone('POST', '/join', code=phone.pulpit.code)[0] == 429
    # Another phone is let in, and a new code lets this one try again.
    assert phone.pulpit.answer('POST', '/join', 'other',
                               code=phone.pulpit.code)[0] == 200
    phone.pulpit.new_code()
    assert phone('POST', '/join', code=phone.pulpit.code)[0] == 200


def test_a_new_code_sends_the_phones_away(phone):
    assert phone.pulpit.phones() == 1
    phone.pulpit.new_code()
    assert phone.pulpit.phones() == 0
    assert phone('GET', '/now', key=phone.key)[0] == 401


def test_a_phone_moves_the_slides_only_when_let(phone, win, monkeypatch):
    def press(path='/next', place=None):
        if place is None:
            place = phone('GET', '/now', key=phone.key)[1]['place']
        phone('POST', path, key=phone.key, place=place)
        return win._show.item
    _live(win, monkeypatch)
    assert press() == 0                     # not let
    phone.pulpit.may_turn = True
    before = phone('GET', '/now', key=phone.key)[1]['place']
    assert press() == 1
    assert press(place=before) == 1         # meant for the slide before
    assert press() == 2
    assert press('/back') == 1
    _live(win, monkeypatch, False)
    assert press() == 1                     # nobody is presenting
    assert not phone('GET', '/now', key=phone.key)[1]['turn']


def test_it_is_off_until_turned_on_and_forgotten_when_turned_off(win, kept):
    assert not win.pulpit.on
    win.pulpit.start('127.0.0.1')
    assert win.pulpit.on and win.pulpit.address.startswith('http://127.0.0.1:')
    code = win.pulpit.code
    win.pulpit.turn_off()
    assert not win.pulpit.on and win.pulpit.code != code
    win.pulpit.come_back()
    assert not win.pulpit.on


@pytest.fixture
def kept(monkeypatch):
    """What is remembered of the phone, in place of the settings."""
    held = {}
    monkeypatch.setattr(pulpit.settings, 'put', held.__setitem__)
    monkeypatch.setattr(pulpit.settings, 'get', lambda k: held.get(k, {}))
    return held


def test_a_phone_is_let_back_in_after_the_window_or_the_app_went(phone, win,
                                                                 kept):
    phone.pulpit.start('127.0.0.1')
    phone.pulpit.allow_turning(True)
    port = phone.pulpit.port
    phone.pulpit.stop()             # the window closed, by mistake
    again = pulpit.Pulpit(win)      # and opened, or the app begun again
    again.come_back()
    try:
        assert (again.on, again.port, again.may_turn) == (True, port, True)
        assert again.code == phone.pulpit.code and again.phones() == 0
        assert again.answer('GET', '/now', 'phone', key=phone.key)[0] == 200
        assert again.phones() == 1
    finally:
        again.turn_off()


@pytest.mark.parametrize('change', [
    {'at': 0}, {'at': 1e12}, {'host': '203.0.113.7'}, {'host': None},
    {'port': 'x'}, {'keys': None}, {'at': 'soon'}])
def test_it_does_not_come_back_late_or_elsewhere_or_damaged(win, kept, change):
    win.pulpit.start('127.0.0.1')
    win.pulpit.stop()
    kept['present_phone'].update(change)
    again = pulpit.Pulpit(win)
    again.come_back()
    assert not again.on


def test_a_new_address_is_answered_and_the_old_one_still_is(phone, win,
                                                            monkeypatch):
    said = []
    monkeypatch.setattr(win, '_say', said.append)
    phone.pulpit.start('127.0.0.1')
    monkeypatch.setattr(pulpit, 'here', lambda: '127.0.0.2')
    for _look in range(5):
        phone.pulpit.follow()                   # the old one is still ours
    assert phone.pulpit.host == '127.0.0.1' and not said
    monkeypatch.setattr(pulpit, '_has', lambda host: host != '127.0.0.1')
    phone.pulpit.follow()
    phone.pulpit.follow()                       # it may be back in a moment
    assert phone.pulpit.host == '127.0.0.1' and not said
    phone.pulpit.follow()
    assert phone.pulpit.host == '127.0.0.2' and len(said) == 1
    for host in ('127.0.0.1', '127.0.0.2'):
        socket.create_connection((host, phone.pulpit.port), 2).close()
    monkeypatch.setattr(pulpit, 'here', lambda: '')     # no network at all
    phone.pulpit.follow()
    assert phone.pulpit.on and len(said) == 1


def test_two_at_once_take_different_ports(win):
    other = pulpit.Pulpit(win)
    win.pulpit.start('127.0.0.1')
    other.start('127.0.0.1')
    try:
        assert win.pulpit.port != other.port
    finally:
        win.pulpit.stop()
        other.stop()


def test_the_page_asks_nothing_of_the_world():
    page = pulpit.page()
    assert '/*WORDS*/' not in page
    assert '/*FILM*/' not in page
    assert not re.search(r'https?://|src="(?!data:)|@import|url\(', page)


def test_the_qr_code_is_one_a_reader_has_read():
    # Read back by zxing when this was written, as were 3,000 others.
    rows = qr.matrix('http://192.168.1.20:8316/#014029')
    assert len(rows) == qr.SIZE and {len(r) for r in rows} == {qr.SIZE}
    packed = ''.join('01'[dark] for row in rows for dark in row).encode()
    assert zlib.crc32(packed) == 1118584184
    longest = 'http://255.255.255.255:65535/#999999'
    assert len(longest) <= qr.LONGEST and qr.matrix(longest)
    with pytest.raises(ValueError):
        qr.matrix('x' * (qr.LONGEST + 1))


def test_a_slide_as_a_picture_is_the_shape_of_the_screen():
    style = slides.Style(width=1440.0)
    made = slide_items.build(slide_items.text_item('One'), style).slides[0]
    blob = slides.png(made, 600)
    assert [int.from_bytes(blob[i:i + 4], 'big') for i in (16, 20)] == [600, 450]
