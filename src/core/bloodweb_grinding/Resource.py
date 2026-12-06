import re
import threading
from pathlib import Path

import cv2
import numpy as np

from config.ConfigLoaderSettings import SETTINGS
from utils.enums import RESOURCE_DIRECTORY


_RE_TEMPLATE_ID = re.compile(r'template_(\d+)', re.IGNORECASE)
_CATEGORY_ALIASES = {
    'addon': 'addon',
    'item': 'item',
    'offering': 'offering',
    'perk': 'perk',
    'box': 'box',
}
_RARITY_TEMPLATE_FOLDER = {
    'addon': 'item',
    'item': 'item',
    'offering': 'offering',
    'perk': 'perk',
}

_RARITY_CENTROIDS_LOCK = threading.Lock()
_RARITY_CENTROIDS_CACHE = {}


def _resolve_template_root():
    """Return the image/template directory, supporting both src/ and repo-root CWD."""
    configured = RESOURCE_DIRECTORY.TEMPLATE.full_path
    if configured.exists():
        return configured
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / 'image' / 'template'


def _compute_bg_mask(bgr_image, alpha_mask):
    """Return a boolean mask over colored rarity background pixels inside alpha."""
    opaque = alpha_mask > 0
    gray = cv2.cvtColor(bgr_image, cv2.COLOR_BGR2GRAY)
    bg_mask = opaque & (gray > 25) & (gray < 170)
    if np.count_nonzero(bg_mask) < 32:
        return opaque
    return bg_mask


def get_rarity_centroids(category):
    """Load canonical CIELAB (a*, b*) centroids for a category from image/template/."""
    template_folder_name = _RARITY_TEMPLATE_FOLDER.get(category)
    if template_folder_name is None:
        return {}

    with _RARITY_CENTROIDS_LOCK:
        if template_folder_name in _RARITY_CENTROIDS_CACHE:
            return _RARITY_CENTROIDS_CACHE[template_folder_name]

        template_dir = _resolve_template_root() / template_folder_name
        centroids = {}
        if template_dir.exists():
            for file in sorted(template_dir.glob('*.png')):
                if not file.stem.isdigit():
                    continue
                img = cv2.imread(str(file), cv2.IMREAD_UNCHANGED)
                if img is None or img.ndim < 3:
                    continue
                bgr = img[:, :, :3]
                if img.shape[2] == 4:
                    alpha = (img[:, :, 3] > 128).astype(np.uint8) * 255
                else:
                    alpha = np.full(bgr.shape[:2], 255, dtype=np.uint8)
                if np.count_nonzero(alpha) == 0:
                    continue
                bg_mask = _compute_bg_mask(bgr, alpha)
                lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
                centroids[int(file.stem)] = lab[bg_mask, 1:].mean(axis=0).astype(np.float32)

        _RARITY_CENTROIDS_CACHE[template_folder_name] = centroids
        return centroids


class TemplateVariant:
    """Precomputed BGR, CIELAB, alpha mask, and inner-crop data for one template scale."""

    __slots__ = (
        'scale',
        'width',
        'height',
        'bgr_image',
        'gray_image',
        'lab_image',
        'alpha_mask',
        'mask_3',
        'bg_mask',
        'bg_t_ab',
        'bg_mean_ab',
        'bg_mean_l',
        'inner_bounds',
        'inner_bgr',
    )

    def __init__(self, bgra_image, scale):
        self.scale = float(scale)
        self.height, self.width = bgra_image.shape[:2]
        self.bgr_image = bgra_image[:, :, :3]
        self.gray_image = cv2.cvtColor(self.bgr_image, cv2.COLOR_BGR2GRAY)
        self.alpha_mask = (bgra_image[:, :, 3] > 128).astype(np.uint8) * 255
        if np.count_nonzero(self.alpha_mask) == 0:
            self.alpha_mask.fill(255)
        self.mask_3 = cv2.merge([self.alpha_mask, self.alpha_mask, self.alpha_mask])

        self.lab_image = cv2.cvtColor(self.bgr_image, cv2.COLOR_BGR2LAB)
        self.bg_mask = _compute_bg_mask(self.bgr_image, self.alpha_mask)

        bg_lab = self.lab_image[self.bg_mask].astype(np.float32)
        self.bg_t_ab = bg_lab[:, 1:]
        self.bg_mean_ab = self.bg_t_ab.mean(axis=0)
        self.bg_mean_l = float(bg_lab[:, 0].mean())

        # Inner 60% crop used for variant-level detail discrimination
        mx = max(1, int(round(self.width * 0.2)))
        my = max(1, int(round(self.height * 0.2)))
        self.inner_bounds = (mx, my, self.width - mx, self.height - my)
        self.inner_bgr = self.bgr_image[my:self.height - my, mx:self.width - mx]


class Resource:
    def __init__(self,
        path=None,
        priority=None,
        threshold=None,
        skip=None
    ):
        self.path = Path(path)

        raw_image = cv2.imread(str(self.path), cv2.IMREAD_UNCHANGED)
        if raw_image is None:
            raise ValueError(f'Failed to load resource image: {self.path}')

        self._base_bgra = self._normalize_to_bgra(raw_image)
        self.height, self.width = self._base_bgra.shape[:2]
        self.grayed_image = cv2.cvtColor(self._base_bgra[:, :, :3], cv2.COLOR_BGR2GRAY)

        self.category = self._infer_category(self.path)
        self.rarity_id = self._infer_rarity_id(self.path)
        self.rarity_centroids = get_rarity_centroids(self.category)

        self._variants_lock = threading.Lock()
        self.base_variant = TemplateVariant(self._base_bgra, scale=1.0)
        self._variants = {1.0: self.base_variant}

        self.priority = priority
        self.skip = skip

        self.threshold = threshold or (
            SETTINGS.get('default_match_and_skip_threshold') if skip
            else SETTINGS.get('default_match_and_grind_threshold')
        )

    @property
    def bgr_image(self):
        return self.base_variant.bgr_image

    @property
    def lab_image(self):
        return self.base_variant.lab_image

    @property
    def alpha_mask(self):
        return self.base_variant.alpha_mask

    @property
    def mask_3(self):
        return self.base_variant.mask_3

    @property
    def bg_mask(self):
        return self.base_variant.bg_mask

    @property
    def bg_mean_ab(self):
        return self.base_variant.bg_mean_ab

    @property
    def bg_mean_l(self):
        return self.base_variant.bg_mean_l

    def get_variant(self, scale=1.0):
        """Return a cached TemplateVariant for the requested scale factor."""
        scale = round(float(scale), 4)
        variant = self._variants.get(scale)
        if variant is not None:
            return variant

        with self._variants_lock:
            variant = self._variants.get(scale)
            if variant is not None:
                return variant

            target_w = max(8, int(round(self.width * scale)))
            target_h = max(8, int(round(self.height * scale)))
            interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
            resized = cv2.resize(self._base_bgra, (target_w, target_h), interpolation=interp)
            variant = TemplateVariant(resized, scale=scale)
            self._variants[scale] = variant
            return variant

    @staticmethod
    def _normalize_to_bgra(image):
        if image.ndim == 2:
            bgr = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
            alpha = np.full(bgr.shape[:2], 255, dtype=np.uint8)
            return np.dstack([bgr, alpha])
        if image.shape[2] == 4:
            return image
        bgr = image[:, :, :3]
        alpha = np.full(bgr.shape[:2], 255, dtype=np.uint8)
        return np.dstack([bgr, alpha])

    @staticmethod
    def _infer_category(path):
        for part in path.parts:
            key = part.lower()
            if key in _CATEGORY_ALIASES:
                return _CATEGORY_ALIASES[key]
        return None

    @staticmethod
    def _infer_rarity_id(path):
        match = _RE_TEMPLATE_ID.search(str(path))
        return int(match.group(1)) if match else None

    def __str__(self):
        if self.skip:
            return f'Resource(path={self.path.name}, priority={self.priority}, threshold={self.threshold}, skip={self.skip})'
        return f'Resource(path={self.path.name}, width={self.width}, height={self.height}, threshold={self.threshold}, priority={self.priority})'
