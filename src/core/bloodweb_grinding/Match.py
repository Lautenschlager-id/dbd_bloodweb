import re

import cv2

from utils.enums import PAINT


_RE_ICON_PREFIX = re.compile(
	r'^(?:T_UI_iconAddon_|T_UI_iconsPerks_|IconAddon_|IconItems_|IconFavors_|IconsPerks_|IconPerks_|IconBox_)'
)


class Match:
	def __init__(self,
		resource,
		x1, y1,
		x2, y2,
		match_threshold,
		skip,
		image_source,
		shape_score=None,
		sqdiff_score=None,
		de_ab=None,
		mean_ab_diff=None,
		mean_l_diff=None,
		scale=1.0,
		rejection_reason=None,
	):
		self.resource = resource

		self.x1 = int(x1)
		self.y1 = int(y1)
		self.x2 = int(x2)
		self.y2 = int(y2)

		self.center_x = (self.x1 + self.x2) / 2
		self.center_y = (self.y1 + self.y2) / 2

		self.match_threshold = float(match_threshold)
		self.skip = skip
		self.image_source = image_source

		self.shape_score = None if shape_score is None else float(shape_score)
		self.sqdiff_score = None if sqdiff_score is None else float(sqdiff_score)
		self.de_ab = None if de_ab is None else float(de_ab)
		self.mean_ab_diff = None if mean_ab_diff is None else float(mean_ab_diff)
		self.mean_l_diff = None if mean_l_diff is None else float(mean_l_diff)
		self.scale = float(scale)
		self.rejection_reason = rejection_reason

	@property
	def short_name(self):
		return _RE_ICON_PREFIX.sub('', self.resource.path.stem)

	def __str__(self):
		if self.rejection_reason:
			prefix = 'Rejected'
		elif self.skip:
			prefix = 'Skipped'
		else:
			prefix = ''

		metrics = []
		if self.shape_score is not None and self.de_ab is not None:
			metrics.append(f'score={self.match_threshold:.5f}')
			metrics.append(f'shape={self.shape_score:.5f}')
			metrics.append(f'dE_ab={self.de_ab:.2f}')
		else:
			metrics.append(f'threshold={self.match_threshold:.5f}')

		if abs(self.scale - 1.0) > 1e-3:
			metrics.append(f'scale={self.scale:.2f}')
		if self.rejection_reason:
			metrics.append(f'reason={self.rejection_reason}')

		metrics.append(f'position=[({self.x1}, {self.y1}), ({self.x2}, {self.y2})]')
		return f'{prefix}Match(name={self.resource.path.name}, {", ".join(metrics)})'

	def paint(self):
		if self.rejection_reason:
			color = (0, 165, 255)
			thickness = 1
		else:
			color = PAINT.RED.value if self.skip else PAINT.GREEN.value
			thickness = PAINT.THICKNESS.value

		cv2.rectangle(
			self.image_source,
			(self.x1, self.y1),
			(self.x2, self.y2),
			color,
			thickness
		)

		label = f'{self.short_name} {self.match_threshold:.2f}'
		if self.de_ab is not None:
			label += f' (dE={self.de_ab:.1f})'
		if self.rejection_reason:
			label += f' [{self.rejection_reason}]'

		self._draw_label(label, color)

	def _draw_label(self, label, color):
		font = cv2.FONT_HERSHEY_SIMPLEX
		font_scale = 0.36
		font_thickness = 1
		(text_w, text_h), baseline = cv2.getTextSize(label, font, font_scale, font_thickness)

		img_h, img_w = self.image_source.shape[:2]
		text_x = max(2, min(self.x1, img_w - text_w - 4))
		if self.y1 >= text_h + 8:
			text_y = self.y1 - 4
		else:
			text_y = min(img_h - 4, self.y2 + text_h + 4)

		bg_x1 = max(0, text_x - 2)
		bg_y1 = max(0, text_y - text_h - 2)
		bg_x2 = min(img_w - 1, text_x + text_w + 2)
		bg_y2 = min(img_h - 1, text_y + baseline)

		cv2.rectangle(self.image_source, (bg_x1, bg_y1), (bg_x2, bg_y2), (18, 18, 18), -1)
		cv2.putText(
			self.image_source,
			label,
			(text_x, text_y),
			font,
			font_scale,
			color,
			font_thickness,
			cv2.LINE_AA
		)
