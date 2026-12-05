"""Image-only wire/validation/pricing contract; no credentials, DB or I/O."""
import base64
import binascii
from decimal import Decimal
import hashlib
import io
import math
import warnings

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

MODEL = '@cf/black-forest-labs/flux-1-schnell'
PROVIDER = 'cloudflare'
STEPS = 4
MAX_BYTES = 8 * 1024 * 1024
MAX_RESPONSE = 4 * ((MAX_BYTES + 2) // 3) + 65536
MAX_DIMENSION = 4096
MAX_PIXELS = 4096 * 4096
PHASH_VERSION = 'atelier-dct32-phash64-v1'
STORAGE_VERSION = 'atelier-webp512-q85-v1'
PRICING = {'source': 'https://developers.cloudflare.com/workers-ai/platform/pricing/',
           'checked_on': '2026-12-03', 'tile_size': 512, 'neurons_per_tile': '4.8',
           'neurons_per_step': '9.6', 'usd_per_1000_neurons': '0.011',
           'free_allocation_neurons_daily': 10000, 'reset': '00:00 UTC',
           'basis': 'published_list_price_estimate_not_actual_bill'}


class ImageError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__('Atelier image rejected: ' + code)


class FluxInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    prompt: str = Field(min_length=1, max_length=2048)
    steps: Literal[4] = STEPS


def estimated_neurons(width, height, steps=STEPS):
    if (type(width) is not int or type(height) is not int or
            not 0 < width <= MAX_DIMENSION or not 0 < height <= MAX_DIMENSION or steps != STEPS):
        raise ImageError('invalid_dimensions_parameters')
    # Rounded-up tiles are a conservative list-price estimate for partial tiles.
    return Decimal('4.8') * math.ceil(width / 512) * math.ceil(height / 512) + Decimal('9.6') * steps


def estimate(width, height):
    neurons = estimated_neurons(width, height)
    return {'neurons': neurons, 'estimated_cost': neurons * Decimal('0.011') / 1000,
            'actual_cost': None, 'cost_currency': 'USD', 'cost_basis': 'estimated',
            'pricing_snapshot': dict(PRICING)}


def decode_payload(value):
    if not isinstance(value, str) or not value or len(value) > 4 * ((MAX_BYTES + 2) // 3):
        raise ImageError('base64_size')
    try:
        result = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise ImageError('invalid_base64') from None
    if not result or len(result) > MAX_BYTES or base64.b64encode(result).decode('ascii') != value:
        raise ImageError('invalid_base64_size')
    return result


def inspect_image(raw, *, perceptual_hash=True):
    """Magic/decoder validation; no EXIF, filenames or textual metadata escape."""
    from PIL import Image, UnidentifiedImageError
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ImageError('image_size')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as image:
                fmt, size = image.format, image.size
                if fmt not in ('PNG', 'JPEG', 'WEBP') or getattr(image, 'n_frames', 1) != 1:
                    raise ImageError('image_format')
                width, height = size
                if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION and width * height <= MAX_PIXELS):
                    raise ImageError('image_dimensions')
                image.verify()
            with Image.open(io.BytesIO(raw)) as image:
                image.load()
                phash = _phash(image) if perceptual_hash else None
    except ImageError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImageError('corrupt_or_bomb_image') from None
    return {'mime': {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp'}[fmt],
            'width': width, 'height': height, 'bytes': len(raw),
            'sha256': hashlib.sha256(raw).hexdigest(), 'phash': phash,
            'phash_version': PHASH_VERSION if phash is not None else None}


def _phash(image):
    """Bounded 32x32 DCT using Pillow and stdlib; no numpy/scipy dependency."""
    from PIL import Image
    pixels = image.convert('L').resize((32, 32), Image.Resampling.LANCZOS).tobytes()
    cosines = [[math.cos((2 * x + 1) * u * math.pi / 64) for x in range(32)] for u in range(8)]
    rows = [[sum(pixels[y * 32 + x] * cosines[u][x] for x in range(32)) for y in range(32)] for u in range(8)]
    values = [sum(rows[u][y] * cosines[v][y] for y in range(32)) for u in range(8) for v in range(8)]
    median = sorted(values[1:])[31]
    bits = [False] + [value > median for value in values[1:]]
    return f'{sum(int(bit) << (63-i) for i,bit in enumerate(bits)):016x}'


def optimize(raw):
    """Validate original, normalize orientation/pixels, encode metadata-free WebP."""
    from PIL import Image, ImageOps, features
    original = inspect_image(raw, perceptual_hash=False)
    original['format'] = original['mime'].split('/')[-1].upper()
    original.pop('phash'); original.pop('phash_version')
    if not features.check('webp'):
        raise ImageError('webp_encoder_unavailable')
    with Image.open(io.BytesIO(raw)) as image:
        image = ImageOps.exif_transpose(image)
        image.thumbnail((512, 512), Image.Resampling.LANCZOS)
        # A fresh pixel image carries no EXIF, ICC, XMP or textual metadata.
        mode = 'RGBA' if 'A' in image.getbands() or 'transparency' in image.info else 'RGB'
        converted = image.convert(mode)
        clean = Image.frombytes(mode, converted.size, converted.tobytes())
        output = io.BytesIO()
        clean.save(output, format='WEBP', quality=85)
    encoded = output.getvalue()
    metadata = inspect_image(encoded)
    return encoded, dict(metadata, original=original, storage_pipeline=STORAGE_VERSION)


def similarity(left, right, threshold=90):
    """Compare stored WebP bytes/pHash on a shared pipeline; no semantic claim."""
    if left.get('storage_pipeline') != STORAGE_VERSION or right.get('storage_pipeline') != STORAGE_VERSION:
        return None
    if left.get('phash_version') != PHASH_VERSION or right.get('phash_version') != PHASH_VERSION:
        return None
    distance = (int(left['phash'], 16) ^ int(right['phash'], 16)).bit_count()
    score = (64-distance) * 100 / 64
    exact = left['sha256'] == right['sha256']
    return {'exact_duplicate':exact, 'near_duplicate':not exact and score >= threshold,
            'distance':distance, 'similarity_percent':score, 'algorithm':'sha256+phash-hamming64',
            'version':PHASH_VERSION, 'basis':STORAGE_VERSION, 'threshold_percent':threshold,
            'threshold_basis':'provisional_configurable_not_human_validated', 'semantic_quality_validated':False}
