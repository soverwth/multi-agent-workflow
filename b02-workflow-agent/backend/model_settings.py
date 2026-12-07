"""Persist public model options atomically; credentials remain process-local."""
import json
import os
from pathlib import Path
import tempfile

FIELDS = ('base_url','model','timeout_seconds','enabled','max_output_tokens',
          'output_token_limit','output_token_parameter','max_continuations')


def restore(client, path):
    path = Path(path)
    if path.is_file() and not client.config.api_key:
        saved = json.loads(path.read_text(encoding='utf-8'))
        client.configure(**{key:value for key,value in saved.items() if key in FIELDS})


def persist(client, path):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    public = client.config.public()
    descriptor, temporary = tempfile.mkstemp(prefix='.model-settings-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'w',encoding='utf-8') as stream:
            json.dump({key:public[key] for key in FIELDS},stream,ensure_ascii=False)
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)
