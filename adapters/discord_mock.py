from datetime import datetime, timedelta


class DiscordMockAdapter:
    def __init__(self):
        self._spaces = [
            {
                'space_id': 'guild_1',
                'space_name': 'DevServer',
                'subgroups': [
                    {'id': '100', 'name': 'general'},
                    {'id': '101', 'name': 'research'},
                ]
            }
        ]

    def get_spaces(self):
        return self._spaces

    def get_messages(self, subgroup_id, start, end):
        now = datetime.utcnow()
        base = now - timedelta(days=1)
        msgs = [
            {
                'message_id': 'd-2001',
                'timestamp': (base + timedelta(minutes=5)).isoformat() + 'Z',
                'author': {'id': '10', 'username': 'dave', 'display_name': 'Dave'},
                'content': 'Welcome to research channel.',
                'reply_to_message_id': None,
                'attachments': [],
            },
            {
                'message_id': 'd-2002',
                'timestamp': (base + timedelta(minutes=6)).isoformat() + 'Z',
                'author': {'id': '11', 'username': None, 'display_name': 'Infra Bot'},
                'content': 'Deployment logs attached.',
                'reply_to_message_id': 'd-2001',
                'attachments': [{'id': 'd_m_1'}],
            }
        ]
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
