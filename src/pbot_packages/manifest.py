"""Strict language-neutral JSON manifest/recipe; never import payload modules."""
import json
import re

from .models import ErrorCode as E, Limits, Manifest, PackageError, Recipe, require


def shape(value, names):
    require(type(value) is dict and set(value) == set(names.split()))


def path_name(value, *, allow_manifest=False):
    require(type(value) is str and 0 < len(value) <= 240
            and re.fullmatch('[A-Za-z0-9_./-]+', value) is not None, E.INVALID_PATH)
    parts = value.split('/')
    for part in parts:
        require(part not in ('', '.', '..') and not part.endswith('.'), E.INVALID_PATH)
        stem = part.split('.')[0].upper()
        require(stem not in ('CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
                            *(f'LPT{i}' for i in range(1, 10))), E.INVALID_PATH)
    require(value.lower() != 'manifest.json' or (allow_manifest and value == 'manifest.json'), E.INVALID_PATH)
    return value


def paths_unique(names):
    lowered = [name.lower() for name in names]
    require(len(lowered) == len(set(lowered)), E.INVALID_PATH)
    occupied = set(lowered)
    for name in lowered:
        parts = name.split('/')
        require(not any('/'.join(parts[:i]) in occupied for i in range(1, len(parts))), E.INVALID_PATH)


def _text(value, maximum, *, empty=False):
    require(type(value) is str and (0 if empty else 1) <= len(value) <= maximum)
    require(not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value))


def _identifier(value):
    require(type(value) is str and re.fullmatch('[A-Za-z0-9_.:-]{1,128}', value) is not None)


def canonical(data, limits=Limits()):
    def primitive(value, depth=0):
        require(depth <= limits.max_depth, E.LIMIT_EXCEEDED)
        if type(value) is dict:
            require(all(type(k) is str for k in value))
            for key, item in value.items():
                primitive(key, depth+1)
                primitive(item, depth+1)
        elif type(value) is list:
            for item in value:
                primitive(item, depth+1)
        elif type(value) is str:
            require(not any(0xD800 <= ord(c) <= 0xDFFF for c in value))
        else:
            require(value is None or type(value) in (bool, int))
    try:
        primitive(data)
        result = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                            allow_nan=False).encode('utf-8')
        require(len(result) <= limits.max_manifest_bytes, E.LIMIT_EXCEEDED)
        return result
    except PackageError:
        raise
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise PackageError() from None


def _data(value, limits):
    if type(value) in (Manifest, Recipe):
        value = value._json
    if type(value) is dict:
        return json.loads(canonical(value, limits))
    try:
        require(type(value) in (str, bytes))
        if type(value) is bytes:
            require(len(value) <= limits.max_manifest_bytes, E.LIMIT_EXCEEDED)
            value = value.decode('utf-8')
        require(len(value.encode('utf-8')) <= limits.max_manifest_bytes, E.LIMIT_EXCEEDED)
        depth, quoted, escaped = 0, False, False
        for char in value:
            if quoted:
                if escaped:
                    escaped = False
                elif char == '\\':
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char in '[{':
                depth += 1
                require(depth <= limits.max_depth, E.LIMIT_EXCEEDED)
            elif char in ']}':
                depth -= 1
        def unique(pairs):
            result = {}
            for key, item in pairs:
                require(key not in result)
                result[key] = item
            return result
        return json.loads(value, object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(PackageError()))
    except PackageError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise PackageError() from None


def _parse(value, *, recipe, limits):
    require(type(limits) is Limits)
    try:
        data = _data(value, limits)
        shape(data, 'format format_version bot_version runtime entrypoint compatibility modes metrics dependencies files')
        require(data['format'] == 'pbot-package' and type(data['format_version']) is int
                and data['format_version'] == 1, E.UNSUPPORTED_FORMAT)
        _text(data['bot_version'], 128)
        shape(data['runtime'], 'language profile')
        require(data['runtime']['language'] in ('python', 'cpp', 'rust'))
        _identifier(data['runtime']['profile'])
        shape(data['entrypoint'], 'path args')
        path_name(data['entrypoint']['path'])
        args = data['entrypoint']['args']
        require(type(args) is list and len(args) <= 128)
        for arg in args:
            require(type(arg) is str and len(arg) <= 4096 and '\x00' not in arg)
        shape(data['compatibility'], 'protocol_version rules_profile')
        require(type(data['compatibility']['protocol_version']) is int
                and data['compatibility']['protocol_version'] in (1, 2)
                and data['compatibility']['rules_profile'] == 'heads-up-nlhe-100bb-v1')
        require(data['modes'] == ['actions', 'metrics'])
        require(type(data['metrics']) is list)
        ids = set()
        for metric in data['metrics']:
            shape(metric, 'id label description')
            _identifier(metric['id'])
            require(metric['id'] not in ids)
            ids.add(metric['id'])
            _text(metric['label'], 128)
            _text(metric['description'], 1024, empty=True)
        shape(data['dependencies'], 'policy descriptors')
        require(data['dependencies']['policy'] == 'offline')
        descriptors = data['dependencies']['descriptors']
        require(type(descriptors) is list and len(descriptors) == len(set(descriptors)))
        inventory = data['files']
        require(type(inventory) is dict and 0 < len(inventory) <= limits.max_files, E.LIMIT_EXCEEDED)
        for name, info in inventory.items():
            path_name(name)
            shape(info, 'role' if recipe else 'role size sha256')
            require(info['role'] in ('code', 'model', 'asset', 'dependency'))
            if not recipe:
                require(type(info['size']) is int and 0 <= info['size'] <= min(2**53-1, limits.max_expanded_bytes),
                        E.LIMIT_EXCEEDED)
                require(type(info['sha256']) is str and re.fullmatch('[0-9a-f]{64}', info['sha256']) is not None)
        paths_unique(['manifest.json', *inventory])
        require(data['entrypoint']['path'] in inventory and inventory[data['entrypoint']['path']]['role'] == 'code')
        for name in descriptors:
            path_name(name)
            require(name in inventory and inventory[name]['role'] == 'dependency')
        encoded = canonical(data, limits)
        if not recipe:
            require(sum(f['size'] for f in inventory.values())+len(encoded) <= limits.max_expanded_bytes,
                    E.LIMIT_EXCEEDED)
        return (Recipe if recipe else Manifest)(encoded)
    except PackageError:
        raise
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        raise PackageError() from None


def parse_recipe(value, *, limits=Limits()):
    return _parse(value, recipe=True, limits=limits)


def parse_manifest(value, *, limits=Limits()):
    return _parse(value, recipe=False, limits=limits)
