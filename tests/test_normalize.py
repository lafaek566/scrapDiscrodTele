from app import normalize_message


def test_normalize_fills_fields():
    raw = {
        'message_id': 1,
        'timestamp': '2025-10-20T00:00:00Z',
        'author': {'id': 123, 'username': None, 'display_name': 'John'},
        'content': 'Hello\nWorld',
    }
    m = normalize_message(raw)
    assert m['message_id'] == '1'
    assert '2025' in m['message_timestamp']
    assert m['author_username'] == ''
    assert m['author_display'] == 'John'
    assert '\n' in m['content_text']
