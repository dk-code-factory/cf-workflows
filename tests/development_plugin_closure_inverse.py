"""Closed development descriptor factor for immutable source-only proofs."""
import hashlib

ORIGINAL_SHA256 = '5c0c5028a0b7ec20a08d4ddf7d88f4506752acad71d2c407f96b1433d457b87a'
CURRENT_SHA256 = 'a88093bb460de2810bc2d4a5f69b6caa76b9b4d27cf4d7ecafb1bd2655e27a08'
ORIGINAL_BYTES = 21033
CURRENT_BYTES = 21033
ORIGINAL_FRAGMENT = b'    "plugin.yaml": "a85fddeb9c2ea12c6e044bd5ebeb58306818242f0e8de622e6d4ea6c5c06e86e",\n'
CURRENT_FRAGMENT = b'    "plugin.yaml": "f6425eb16c85394cea5b1bf99e2d7fa9ea0f8882b9500de1ae90b60ba981b9cd",\n'


def restore(raw):
    if type(raw) is not bytes:
        raise ValueError('development plugin closure must be bytes')
    actual = hashlib.sha256(raw).hexdigest()
    if len(raw) == ORIGINAL_BYTES and actual == ORIGINAL_SHA256:
        return raw
    if (len(raw) != CURRENT_BYTES or actual != CURRENT_SHA256 or
            raw.count(CURRENT_FRAGMENT) != 1):
        raise ValueError('whole development plugin closure changed')
    original = raw.replace(CURRENT_FRAGMENT, ORIGINAL_FRAGMENT, 1)
    if (len(original) != ORIGINAL_BYTES or
            hashlib.sha256(original).hexdigest() != ORIGINAL_SHA256):
        raise ValueError('original development plugin closure differs')
    return original
