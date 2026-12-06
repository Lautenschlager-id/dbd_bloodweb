from concurrent.futures import ThreadPoolExecutor
import math
import os
import threading

import cv2
import numpy as np

from .Match import Match
from config.ConfigLoaderSettings import SETTINGS
from utils.enums import MATCH
from utils.logger import logger


_PEAK_KERNEL = np.ones((5, 5), np.uint8)

_STAGE1_FLOOR_CAP = 0.60
_STAGE1_FLOOR_OFFSET = 0.15
_STAGE1_MAX_PEAKS = 12
_ROI_REFINE_PAD = 3

_CANDIDATE_FLOOR_CAP = 0.70
_MAX_MEAN_AB_DIFF = 18.0
_MAX_BG_DE_AB = 24.0
_MIN_PATCH_L = 35.0
_MAX_L_DROP = 18.0
_MAX_L_RISE = 70.0
_RARITY_MARGIN = 6.0
_BROWN_ORANGE_MARGIN = 8.0

_W_SHAPE = 0.55
_W_SQDIFF = 0.20
_W_COLOR = 0.15
_W_INNER = 0.10
_COLOR_EXP_SIGMA = 20.0

_NMS_IOU_THRESHOLD = 0.30
_NMS_CENTER_DIST_RATIO = 0.50

_CALIBRATION_ALT_SCALES = (0.88, 0.94, 1.06)
_CALIBRATION_LOCK_SCORE = 0.88
_CALIBRATION_ACCEPT_SCORE = 0.82
_CALIBRATION_MIN_IMPROVEMENT = 0.03
_CALIBRATION_TRIGGER_STAGE1 = 0.55


def _compute_iou(box_a, box_b):
	ax1, ay1, ax2, ay2 = box_a.x1, box_a.y1, box_a.x2, box_a.y2
	bx1, by1, bx2, by2 = box_b.x1, box_b.y1, box_b.x2, box_b.y2

	ix1 = max(ax1, bx1)
	iy1 = max(ay1, by1)
	ix2 = min(ax2, bx2)
	iy2 = min(ay2, by2)
	if ix2 <= ix1 or iy2 <= iy1:
		return 0.0

	inter = float((ix2 - ix1) * (iy2 - iy1))
	area_a = float((ax2 - ax1) * (ay2 - ay1))
	area_b = float((bx2 - bx1) * (by2 - by1))
	union = area_a + area_b - inter
	return inter / union if union > 0.0 else 0.0


def _boxes_overlap(box_a, box_b):
	if _compute_iou(box_a, box_b) > _NMS_IOU_THRESHOLD:
		return True

	min_dim = min(
		box_a.x2 - box_a.x1,
		box_a.y2 - box_a.y1,
		box_b.x2 - box_b.x1,
		box_b.y2 - box_b.y1,
	)
	dx = box_a.center_x - box_b.center_x
	dy = box_a.center_y - box_b.center_y
	return math.hypot(dx, dy) < (_NMS_CENTER_DIST_RATIO * min_dim)


class ImageMatcher:
	resources = None
	_calibrated_scales = {}
	_probed_categories = set()
	_calibration_lock = threading.Lock()

	@classmethod
	def set_resources(cls, resources):
		logger.init(
			'match'
			, 'Resources received!'
		)
		cls.resources = resources
		with cls._calibration_lock:
			cls._calibrated_scales = {}
			cls._probed_categories = set()

	@classmethod
	def _get_category_scale(cls, category):
		if category is None:
			return 1.0
		with cls._calibration_lock:
			return cls._calibrated_scales.get(category, 1.0)

	def __init__(self, image_source, result_directory):
		self.image_source = cv2.imread(str(image_source))
		if self.image_source is None:
			raise ValueError(f'Failed to load source image: {image_source}')

		self.paint_image = self.image_source.copy()
		self.gray_image_source = cv2.cvtColor(self.image_source, cv2.COLOR_BGR2GRAY)
		self.lab_image_source = cv2.cvtColor(self.image_source, cv2.COLOR_BGR2LAB)

		self.result_directory = result_directory
		self.log_skipped_matches = SETTINGS.get('log_skipped_matches')
		self.debug_matching = bool(SETTINGS.get('debug_matching'))

	def match_with_resource(self, resource, scale=1.0):
		"""Match one resource read-only against the screenshot and return accepted Matches."""
		accepted, _, _ = self._match_resource_with_diagnostics(
			resource,
			scale=scale,
			collect_rejected=False,
		)
		return accepted

	def _match_resource_with_diagnostics(self, resource, scale=1.0, collect_rejected=False):
		variant = resource.get_variant(scale)
		img_h, img_w = self.image_source.shape[:2]
		width, height = variant.width, variant.height
		if height > img_h or width > img_w:
			return [], [], 0.0

		# Stage 1: fast FFT-accelerated grayscale localization, then exact masked BGR refinement on peaks
		coarse_map = cv2.matchTemplate(
			self.gray_image_source,
			variant.gray_image,
			cv2.TM_CCOEFF_NORMED,
		)
		np.nan_to_num(coarse_map, nan=0.0, posinf=0.0, neginf=0.0, copy=False)
		stage1_max = float(coarse_map.max())

		stage1_floor = min(float(resource.threshold) - _STAGE1_FLOOR_OFFSET, _STAGE1_FLOOR_CAP)
		if stage1_max < stage1_floor:
			return [], [], stage1_max

		local_max = cv2.dilate(coarse_map, _PEAK_KERNEL)
		ys, xs = np.where((coarse_map >= stage1_floor) & (coarse_map == local_max))
		if len(xs) == 0:
			return [], [], stage1_max

		scores = coarse_map[ys, xs]
		order = np.argsort(-scores)
		min_peak_dist = 0.5 * min(width, height)
		stage2_floor = min(float(resource.threshold), _CANDIDATE_FLOOR_CAP)

		accepted = []
		rejected = []
		evaluated_centers = []

		for idx in order:
			if len(evaluated_centers) >= _STAGE1_MAX_PEAKS:
				break
			x1 = int(xs[idx])
			y1 = int(ys[idx])
			cx = x1 + width * 0.5
			cy = y1 + height * 0.5
			if any(math.hypot(cx - ex, cy - ey) < min_peak_dist for (ex, ey) in evaluated_centers):
				continue
			evaluated_centers.append((cx, cy))

			rx1, ry1, shape_score = self._refine_peak_masked_bgr(variant, x1, y1, img_w, img_h)
			if shape_score < stage2_floor:
				continue

			candidate = self._evaluate_candidate(
				resource=resource,
				variant=variant,
				x1=rx1,
				y1=ry1,
				shape_score=shape_score,
			)
			if candidate.rejection_reason is None:
				accepted.append(candidate)
			elif collect_rejected:
				rejected.append(candidate)

		return accepted, rejected, stage1_max

	def _refine_peak_masked_bgr(self, variant, x1, y1, img_w, img_h):
		"""Refine coarse peak inside a small ROI using masked BGR TM_CCOEFF_NORMED."""
		width, height = variant.width, variant.height
		roi_x1 = max(0, x1 - _ROI_REFINE_PAD)
		roi_y1 = max(0, y1 - _ROI_REFINE_PAD)
		roi_x2 = min(img_w, x1 + width + _ROI_REFINE_PAD)
		roi_y2 = min(img_h, y1 + height + _ROI_REFINE_PAD)

		roi_bgr = self.image_source[roi_y1:roi_y2, roi_x1:roi_x2]
		masked_map = cv2.matchTemplate(
			roi_bgr,
			variant.bgr_image,
			cv2.TM_CCOEFF_NORMED,
			mask=variant.mask_3,
		)
		np.nan_to_num(masked_map, nan=0.0, posinf=0.0, neginf=0.0, copy=False)
		_, max_val, _, max_loc = cv2.minMaxLoc(masked_map)
		return roi_x1 + max_loc[0], roi_y1 + max_loc[1], float(max_val)

	def _evaluate_candidate(self, resource, variant, x1, y1, shape_score):
		width, height = variant.width, variant.height
		x2, y2 = x1 + width, y1 + height

		patch_bgr = self.image_source[y1:y2, x1:x2]
		patch_lab = self.lab_image_source[y1:y2, x1:x2]

		p_bg_lab = patch_lab[variant.bg_mask].astype(np.float32)
		p_ab = p_bg_lab[:, 1:]
		p_mean_ab = p_ab.mean(axis=0)

		mean_ab_diff = float(np.linalg.norm(p_mean_ab - variant.bg_mean_ab))
		de_ab = float(np.linalg.norm(p_ab - variant.bg_t_ab, axis=1).mean())
		p_mean_l = float(p_bg_lab[:, 0].mean())
		mean_l_diff = abs(p_mean_l - variant.bg_mean_l)

		sqdiff_val = float(
			cv2.matchTemplate(
				patch_bgr,
				variant.bgr_image,
				cv2.TM_SQDIFF_NORMED,
				mask=variant.mask_3,
			)[0, 0]
		)
		sqdiff_score = max(0.0, min(1.0, 1.0 - sqdiff_val)) if np.isfinite(sqdiff_val) else 0.0

		mx, my, ix2, iy2 = variant.inner_bounds
		inner_val = float(
			cv2.matchTemplate(
				patch_bgr[my:iy2, mx:ix2],
				variant.inner_bgr,
				cv2.TM_CCOEFF_NORMED,
			)[0, 0]
		)
		inner_score = max(0.0, min(1.0, inner_val)) if np.isfinite(inner_val) else 0.0

		color_score = math.exp(-de_ab / _COLOR_EXP_SIGMA)
		composite_score = (
			_W_SHAPE * shape_score
			+ _W_SQDIFF * sqdiff_score
			+ _W_COLOR * color_score
			+ _W_INNER * inner_score
		)

		rejection_reason = self._check_candidate_gates(
			resource=resource,
			variant=variant,
			p_mean_ab=p_mean_ab,
			mean_ab_diff=mean_ab_diff,
			de_ab=de_ab,
			p_mean_l=p_mean_l,
			composite_score=composite_score,
		)

		return Match(
			resource=resource,
			x1=x1,
			y1=y1,
			x2=x2,
			y2=y2,
			match_threshold=composite_score,
			skip=resource.skip,
			image_source=self.paint_image,
			shape_score=shape_score,
			sqdiff_score=sqdiff_score,
			de_ab=de_ab,
			mean_ab_diff=mean_ab_diff,
			mean_l_diff=mean_l_diff,
			scale=variant.scale,
			rejection_reason=rejection_reason,
		)

	@staticmethod
	def _check_candidate_gates(
		resource,
		variant,
		p_mean_ab,
		mean_ab_diff,
		de_ab,
		p_mean_l,
		composite_score,
	):
		if resource.rarity_id is not None and resource.rarity_id in resource.rarity_centroids:
			dists = {
				rid: float(np.linalg.norm(p_mean_ab - centroid))
				for rid, centroid in resource.rarity_centroids.items()
			}
			best_rid = min(dists, key=dists.get)
			if best_rid != resource.rarity_id:
				margin = (
					_BROWN_ORANGE_MARGIN
					if {best_rid, resource.rarity_id} == {1, 6}
					else _RARITY_MARGIN
				)
				if dists[resource.rarity_id] > dists[best_rid] + margin:
					return f'rarity:{resource.rarity_id}!={best_rid}'

		if mean_ab_diff > _MAX_MEAN_AB_DIFF or de_ab > _MAX_BG_DE_AB:
			return 'color'

		min_l = max(_MIN_PATCH_L, variant.bg_mean_l - _MAX_L_DROP)
		max_l = variant.bg_mean_l + _MAX_L_RISE
		if p_mean_l < min_l or p_mean_l > max_l:
			return 'luminance'

		if composite_score < resource.threshold:
			return 'threshold'

		return None

	def _run_parallel_matching(self, resource_scale_pairs, collect_rejected=False):
		if not resource_scale_pairs:
			return []
		max_workers = min(len(resource_scale_pairs), max(8, os.cpu_count() or 8))
		with ThreadPoolExecutor(max_workers=max_workers) as executor:
			futures = [
				executor.submit(
					self._match_resource_with_diagnostics,
					resource,
					scale,
					collect_rejected,
				)
				for resource, scale in resource_scale_pairs
			]
			return [future.result() for future in futures]

	def _calibrate_uncalibrated_categories(self, base_results):
		"""Auto-calibrate scale once per category if scale=1.0 lacks high-confidence matches."""
		by_category = {}
		for resource, result in zip(self.resources, base_results):
			cat = resource.category
			if cat is None:
				continue
			by_category.setdefault(cat, []).append((resource, result))

		with self._calibration_lock:
			uncalibrated = [
				cat for cat in by_category
				if cat not in self._calibrated_scales and cat not in self._probed_categories
			]

		for cat in uncalibrated:
			cat_entries = by_category[cat]
			base_scores = [
				m.match_threshold
				for _, (accepted, _, _) in cat_entries
				for m in accepted
			]
			base_best = max(base_scores, default=0.0)
			if base_best >= _CALIBRATION_LOCK_SCORE:
				with self._calibration_lock:
					self._calibrated_scales[cat] = 1.0
				continue

			cat_stage1_max = max((s1_max for _, (_, _, s1_max) in cat_entries), default=0.0)
			if cat_stage1_max < _CALIBRATION_TRIGGER_STAGE1:
				continue

			cat_resources = [res for res, _ in cat_entries]
			best_scale = 1.0
			best_score = base_best
			best_results = None

			for alt_scale in _CALIBRATION_ALT_SCALES:
				alt_results = self._run_parallel_matching(
					[(res, alt_scale) for res in cat_resources],
					collect_rejected=self.debug_matching,
				)
				alt_best = max(
					(
						m.match_threshold
						for accepted, _, _ in alt_results
						for m in accepted
					),
					default=0.0,
				)
				if alt_best > best_score:
					best_score = alt_best
					best_scale = alt_scale
					best_results = alt_results

			with self._calibration_lock:
				self._probed_categories.add(cat)
				if best_results is not None and best_score >= _CALIBRATION_ACCEPT_SCORE and best_score >= base_best + _CALIBRATION_MIN_IMPROVEMENT:
					self._calibrated_scales[cat] = best_scale
					idx_map = {id(res): new_res for res, new_res in zip(cat_resources, best_results)}
					for i, res in enumerate(self.resources):
						if id(res) in idx_map:
							base_results[i] = idx_map[id(res)]
				elif base_best >= _CALIBRATION_ACCEPT_SCORE:
					self._calibrated_scales[cat] = 1.0

		return base_results

	@staticmethod
	def _apply_global_nms(candidates):
		sorted_candidates = sorted(
			candidates,
			key=lambda m: (
				-m.match_threshold,
				0 if m.skip else 1,
				m.resource.priority,
				m.resource.path.name,
				m.x1,
				m.y1,
			),
		)

		kept = []
		for candidate in sorted_candidates:
			if any(_boxes_overlap(candidate, existing) for existing in kept):
				continue
			kept.append(candidate)
		return kept

	def match_with_all_resources(self):
		logger.init(
			'match'
			, 'Matching all resources'
			, log_level=1
		)

		resources = self.resources or []
		resource_scale_pairs = [
			(resource, self._get_category_scale(resource.category))
			for resource in resources
		]

		results = self._run_parallel_matching(
			resource_scale_pairs,
			collect_rejected=self.debug_matching,
		)
		results = self._calibrate_uncalibrated_categories(results)

		all_accepted = []
		all_rejected = []
		for accepted, rejected, _ in results:
			all_accepted.extend(accepted)
			all_rejected.extend(rejected)

		matched_locations = self._apply_global_nms(all_accepted)

		logger.action(
			'['
			, log_level=2
		)

		matched_locations_no_skip = []
		for match in matched_locations:
			if not match.skip or self.log_skipped_matches:
				logger.detail(
					str(match)
					, log_level=3
				)

			match.paint()

			if not match.skip:
				matched_locations_no_skip.append(match)

		if self.debug_matching and all_rejected:
			for rej in sorted(all_rejected, key=lambda m: -m.shape_score)[:25]:
				if any(_boxes_overlap(rej, kept) for kept in matched_locations):
					continue
				logger.detail(str(rej), log_level=3)
				rej.paint()

		logger.action(
			']'
			, log_level=2
		)

		if self.result_directory is not None:
			cv2.imwrite(f'{self.result_directory}{MATCH.FILENAME.value}', self.paint_image)

		return matched_locations_no_skip
