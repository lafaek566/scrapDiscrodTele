from datetime import datetime, timedelta


class TelegramMockAdapter:
    def __init__(self):
        # sample spaces with subgroups (topics)
        self._spaces = [
            {
                'space_id': '-1001234567890',
                'space_name': 'Stocksense',
                'subgroups': [
                    {'id': '42', 'name': 'Riset-Topik A'},
                    {'id': '43', 'name': 'Riset-Topik B'},
                ]
            }
        ]

    def get_spaces(self):
        return self._spaces

    def get_messages(self, subgroup_id, start, end):
        # return a small set of mock messages
        now = datetime.utcnow()
        base = now - timedelta(days=2)
        msgs = [
            {
                'message_id': 1001,
                'timestamp': (base + timedelta(minutes=1)).isoformat() + 'Z',
                'author': {'id': 1, 'username': 'alice', 'display_name': 'Alice'},
                'content': 'Halo tim, riset update.',
                'reply_to_message_id': None,
                'attachments': [],
            },
            {
                'message_id': 1002,
                'timestamp': (base + timedelta(minutes=2)).isoformat() + 'Z',
                'author': {'id': 2, 'username': None, 'display_name': 'Bot'},
                'content': 'Auto-notif: data processed.',
                'reply_to_message_id': 1001,
                'attachments': [{'id': 'm_1'}],
            },
            {
                'message_id': 1003,
                'timestamp': (base + timedelta(minutes=3)).isoformat() + 'Z',
                'author': {'id': 3, 'username': 'carol', 'display_name': 'Carol'},
                'content': 'Thanks @alice\nNoted.',
                'reply_to_message_id': 1001,
                'attachments': [],
            }
        ]
        # filtering by subgroup is ignored in mock, but return list
        return msgs

    def get_subgroup_name(self, subgroup_id):
        for s in self._spaces:
            for sg in s['subgroups']:
                if sg['id'] == str(subgroup_id):
                    return sg['name']
        return None

    def get_space_name(self, subgroup_id):
        for s in self._spaces:
            for sg in s['subgroups']:
                if sg['id'] == str(subgroup_id):
                    return s['space_name']
        return None

    def get_space_id(self, subgroup_id):
        for s in self._spaces:
            for sg in s['subgroups']:
                if sg['id'] == str(subgroup_id):
                    return s['space_id']
        return None
