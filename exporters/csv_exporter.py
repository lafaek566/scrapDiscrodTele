import csv
import json


def write_csv_export(export_meta, messages, out_path):
    # columns aligned with client spec (required subset)
    headers = [
        'export_id', 'platform', 'chat_type', 'space_id', 'space_name', 'topic_or_subgroup_name',
        'message_id', 'reply_to_message_id', 'author_id', 'author_username', 'author_display',
        'content_text', 'attachment_ids', 'attachment_count', 'attachment_filenames', 'received_at', 'message_link'
    ]

    with open(out_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for m in messages:
            row = {
                'export_id': export_meta.get('export_id'),
                'platform': export_meta.get('platform'),
                'chat_type': export_meta.get('chat_type', ''),
                'space_id': export_meta.get('space_id'),
                'space_name': export_meta.get('space_name'),
                'topic_or_subgroup_name': export_meta.get('sub_group_name'),
                'message_id': m.get('message_id'),
                'reply_to_message_id': m.get('reply_to_message_id') or '',
                'author_id': m.get('author_id'),
                'author_username': m.get('author_username') or '-',
                'author_display': m.get('author_display'),
                'content_text': m.get('content_text'),
                'attachment_ids': json.dumps(m.get('attachment_ids', []), ensure_ascii=False),
                'attachment_count': m.get('attachment_count', 0),
                'attachment_filenames': '[]',
                'received_at': m.get('message_timestamp'),
                'message_link': m.get('message_link', ''),
            }
            writer.writerow(row)
