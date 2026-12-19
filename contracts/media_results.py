from sqlalchemy import text


async def lock_targets(db, file_id):
    return await db.scalar(text('SELECT lock_media_targets(:source)'), {'source': file_id})


async def apply_text(db, file_id, targets, body, transcript_id=None):
    await db.execute(text(
        'SELECT apply_media_text(:source, CAST(:targets AS integer[]), :body, CAST(:artifact AS uuid))'
    ), {'source': file_id, 'targets': targets, 'body': body, 'artifact': transcript_id})
