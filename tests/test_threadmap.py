from app import map_threads


def test_thread_mapping_children():
    msgs = [
        {'message_id': '1', 'reply_to_message_id': ''},
        {'message_id': '2', 'reply_to_message_id': '1'},
        {'message_id': '3', 'reply_to_message_id': '1'},
        {'message_id': '4', 'reply_to_message_id': '2'},
    ]
    mapped = map_threads(msgs)
    lookup = {m['message_id']: m for m in mapped}
    assert lookup['1']['children'] == ['2','3']
    assert lookup['2']['children'] == ['4']
    assert lookup['3']['children'] == []
