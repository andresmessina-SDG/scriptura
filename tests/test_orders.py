"""The orders of service, as they are kept and as they travel."""
import json

import pytest

import orders
import paths

VERSE = {'kind': 'bible', 'module': 'KJVA', 'second': '', 'book': 'John',
         'chapter': 3, 'verses': [16, 17], 'one': False}


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(orders, 'ORDERS_FILE', str(tmp_path / 'orders.json'))
    monkeypatch.setattr(orders, '_cache', None)
    monkeypatch.setattr(orders, '_load_failed', False)
    monkeypatch.setattr(paths, 'order_pictures_dir', lambda: str(tmp_path))
    return tmp_path


def _again(monkeypatch):
    monkeypatch.setattr(orders, '_cache', None)


def test_an_order_is_read_back_as_it_was_written(monkeypatch):
    order_id = orders.create(' Sunday  morning ', [VERSE])
    assert orders.add(order_id, [{'kind': 'creed', 'creed': 'nicene'}])
    _again(monkeypatch)
    order = orders.get(order_id)
    assert order['title'] == 'Sunday morning'
    assert order['items'] == [VERSE, {'kind': 'creed', 'creed': 'nicene'}]


def test_the_order_last_worked_on_comes_first():
    first, second = orders.create('a'), orders.create('b')
    orders.save(first, 'a', [VERSE])
    assert [o['id'] for o in orders.all_orders()] == [first, second]


def test_a_deleted_order_can_be_put_back(monkeypatch):
    order_id = orders.create('a', [VERSE])
    gone = orders.delete(order_id)
    assert orders.get(order_id) is None
    assert orders.restore(gone)
    _again(monkeypatch)
    assert orders.get(order_id) == gone


@pytest.mark.parametrize('bad', [
    None, 'x', {}, {'kind': 'film'}, {'kind': 'bible', 'module': 'KJVA'},
    {**VERSE, 'chapter': '3'}, {'kind': 'text', 'title': '', 'words': ''},
    {'kind': 'picture', 'source': 'file', 'image': '../../secret.png'},
    {'kind': 'picture', 'source': 'art', 'image': '/etc/passwd'},
])
def test_an_item_that_cannot_be_shown_is_left_out(bad):
    assert orders.clean(bad) is None


def test_a_damaged_store_is_set_aside_not_written_over(store, monkeypatch):
    (store / 'orders.json').write_text('{not json')
    assert orders.all_orders() == []
    assert orders.load_failed()
    orders.create('new')
    assert any(p.read_text() == '{not json'
               for p in store.iterdir() if p.name != 'orders.json')


def test_a_file_takes_its_own_pictures_with_it(store):
    from gi.repository import GdkPixbuf
    pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 3000, 30)
    pix.fill(0x336699ff)
    pix.savev(str(store / 'wide.png'), 'png', [], [])
    name = orders.keep_picture(str(store / 'wide.png'))
    kept = GdkPixbuf.Pixbuf.new_from_file(orders.picture_path(name))
    assert kept.get_width() == orders._LONGEST
    item = {'kind': 'picture', 'source': 'file', 'image': name,
            'title': 'Wide', 'caption': '', 'credit': ''}
    doc = json.loads(json.dumps(orders.to_file(
        {'title': 'Sunday', 'items': [item, VERSE]})))
    (store / name).unlink()
    order = orders.get(orders.from_file(doc))
    assert order['title'] == 'Sunday' and order['items'][1] == VERSE
    assert (store / order['items'][0]['image']).exists()


@pytest.mark.parametrize('doc', [
    [], {'format': 'scriptura-study-data', 'version': 1},
    {'format': orders.FILE_FORMAT, 'version': 99},
    {'format': orders.FILE_FORMAT, 'version': 1, 'pictures': {'a.png': '%%'},
     'items': [{'kind': 'picture', 'source': 'file', 'image': 'a.png'}]},
])
def test_a_file_that_is_no_order_is_refused(doc):
    with pytest.raises(ValueError):
        orders.from_file(doc)
    assert orders.all_orders() == []
