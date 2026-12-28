"""Studio Core editorial v1. Validate metadata only; never execute cues."""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

import jsonschema

SCHEMA = json.loads(Path(__file__).with_name('episode-v1.schema.json').read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate key: {key}')
        result[key] = value
    return result


def digest(doc):
    body = {k: v for k, v in doc.items() if k != 'approval'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def check(doc):
    VALIDATOR.validate(doc)
    sources = {}
    for item in doc['sources']:
        url = urlsplit(item['url'])
        if not url.hostname or url.username is not None or url.port == 0:
            raise ValueError('invalid source URL')
        if item['id'] in sources:
            raise ValueError('duplicate source')
        sources[item['id']] = item
    seen = set()
    duration = 0
    for scene in doc['scenes']:
        if scene['id'] in seen:
            raise ValueError('duplicate scene')
        seen.add(scene['id'])
        duration += scene['frames']
        last = -1
        for cue in scene['cues']:
            if not last <= cue['frame'] < scene['frames']:
                raise ValueError('unordered or out-of-range cue')
            last = cue['frame']
            refs = cue['refs']
            if cue['kind'] == 'fact' and not refs:
                raise ValueError('fact requires citation')
            if set(refs) - sources.keys():
                raise ValueError('unknown source')
    approval = doc['approval']
    fingerprint = digest(doc)
    if approval['state'] == 'approved':
        if approval.get('sha256') != fingerprint or not approval.get('reviewer'):
            raise ValueError('missing or stale approval metadata')
        if any(s['status'] != 'verified' for s in sources.values()):
            raise ValueError('unverified sources')
    elif set(approval) != {'state'}:
        raise ValueError('unexpected approval metadata')
    return {'state': approval['state'], 'sha256': fingerprint, 'frames': duration, 'fps': doc['fps']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('episode', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(check(json.loads(args.episode.read_text(), object_pairs_hook=unique))))
    except (ValueError, OSError, jsonschema.ValidationError) as exc:
        parser.error(str(exc).splitlines()[0])
