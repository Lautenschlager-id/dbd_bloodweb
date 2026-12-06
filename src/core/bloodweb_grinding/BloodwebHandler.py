import math
import pyautogui
import pytesseract
import re
from sys import exit
from time import sleep

from .ImageMatcher import ImageMatcher
from config.ConfigLoaderSettings import SETTINGS
from utils.CoordinateController import CoordinateController
from utils.enums import (
	GRIND_STRATEGY,
	REGION_BLOODWEB,
	REGION_BLOODWEB_AUTO_UNLOCK,
	REGION_LEVEL,
	REGION_BULK_SPEND,
	REGION_BULK_SPEND_ADD_LEVEL,
	REGION_BULK_SPEND_PAY,
)
from utils.functions import create_directory
from utils.logger import logger
from utils.ResolutionAdapter import ResolutionAdapter

class BloodwebHandler:
	_initialized = False

	has_bloodweb_level_controller = None
	RE_BLOODWEB_LEVEL = re.compile(r'BLOODWEB LEVEL (\d+)', re.IGNORECASE)

	strategy_lambda = None

	average_distance_between_two_nodes = None

	use_bulk_spend = None
	bulk_spend_bloodweb_level_10 = None

	maximum_prestiges = -1
	maximum_levels = -1

	grind_strategy = {
		GRIND_STRATEGY.PRIORITY_THEN_CLOSER_TO_CENTER.value: lambda match, distance_fn: (
			-match.resource.priority,
			-distance_fn(match.center_x, match.center_y)
		),
		GRIND_STRATEGY.PRIORITY_THEN_FURTHER_TO_CENTER.value: lambda match, distance_fn: (
			-match.resource.priority,
			distance_fn(match.center_x, match.center_y)
		),
		GRIND_STRATEGY.DISTANCE_CLOSER.value: lambda match, distance_fn: (
			-distance_fn(match.center_x, match.center_y)
		),
		GRIND_STRATEGY.DISTANCE_FURTHER.value: lambda match, distance_fn: (
			distance_fn(match.center_x, match.center_y)
		),
		GRIND_STRATEGY.PRIORITY.value: lambda match, distance_fn: (
			-match.resource.priority
		)
	}

	@classmethod
	def initialize(cls):
		cls.grind_strategy[GRIND_STRATEGY.DEFAULT.value] = (
			cls.grind_strategy[GRIND_STRATEGY.PRIORITY_THEN_CLOSER_TO_CENTER.value]
		)
		cls.strategy_lambda = cls.grind_strategy[SETTINGS.get('grind_strategy')]

		AVERAGE_DISTANCE_WIDTH = ResolutionAdapter.get_width(113)
		cls.average_distance_between_two_nodes = math.sqrt( 2 * ((AVERAGE_DISTANCE_WIDTH // 2) ** 2) )

		if SETTINGS.get('use_bloodweb_level_controller') is False:
			pass_fn = lambda *_: None
			cls.get_bloodweb_level = pass_fn
			cls._check_bloodweb_level_metadata = pass_fn
			cls._set_bloodweb_level_metadata = pass_fn
		else:
			cls.use_bulk_spend = SETTINGS.get('use_bulk_spend')
			if cls.use_bulk_spend:
				cls.bulk_spend_bloodweb_level_10 = SETTINGS.get('bulk_spend_bloodweb_level_10')

	@classmethod
	def set_maximum_prestiges(cls, maximum_prestiges):
		logger.init(
			'bloodweb'
			, 'Set maximum prestiges on this run to <{}>'
			, maximum_prestiges
		)
		cls.maximum_prestiges = maximum_prestiges

	@classmethod
	def set_maximum_levels(cls, maximum_levels):
		logger.init(
			'bloodweb'
			, 'Set maximum levels on this run to <{}>'
			, maximum_levels
		)
		cls.maximum_levels = maximum_levels

	def __new__(cls, *args, **kwargs):
		if cls._initialized is False:
			cls._initialized = True
			cls.initialize()
		return super().__new__(cls)

	def __init__(self):
		self.nodes = None

		self.region_bloodweb = CoordinateController(REGION_BLOODWEB)
		self.region_bloodweb.set_action_rectangle(
			x=373,
			y=206,
			width=1080,
			height=1073
		)

		self.region_bloodweb_auto_unlock = CoordinateController(REGION_BLOODWEB_AUTO_UNLOCK)
		self.region_bloodweb_auto_unlock.set_action_rectangle(
			x=875,
			y=690,
			width=65,
			height=40
		)

		self.region_level = CoordinateController(REGION_LEVEL)
		self.region_level.set_action_rectangle(
			x=493,
			y=93,
			width=440,
			height=40
		)
		
		self.region_bulk_spend = CoordinateController(REGION_BULK_SPEND)
		self.region_bulk_spend.set_action_rectangle(
			x=1360,
			y=213,
			width=100,
			height=100
		)

		self.region_bulk_spend_add_level = CoordinateController(REGION_BULK_SPEND_ADD_LEVEL)
		self.region_bulk_spend_add_level.set_action_rectangle(
			x=1500,
			y=626,
			width=60,
			height=60
		)

		self.region_bulk_spend_pay = CoordinateController(REGION_BULK_SPEND_PAY)
		self.region_bulk_spend_pay.set_action_rectangle(
			x=1866,
			y=1093,
			width=166,
			height=46
		)

		self.captured_bloodweb_level = None
		# Current level included; Used for levels [1,11]\{10} or [11]*
		self.skip_x_bloodweb_levels = 0
		# Current level is not included; Used for level transitions 9>10*, 10>11*, 11>12*, 49>50, 50>1
		self.get_bloodweb_level_after_x_levels = 0
		# Current level included; Used for levels [1,11] or [1,9]*
		self.bulk_spend_x_bloodweb_levels = 0
		# *depending on the settings

	def grind_once(self, iteration):
		logger.init(
			'bloodweb'
			, 'Processing iteration <{}>'
			, iteration
		)

		result_directory = create_directory(
			logger.get_result_folder(),
			f'{iteration:03d}'
		)

		# helps identifying when the screenshot was taken
		(screenshot_path, _) = self.region_bloodweb.take_screenshot(result_directory)
		pyautogui.moveTo(self.region_bloodweb.x, self.region_bloodweb.height)

		if self.bulk_spend_x_bloodweb_levels > 0:
			self.use_bulk_spending()
			return

		matched_bloodweb_nodes = ImageMatcher(
			image_source=screenshot_path,
			result_directory=result_directory
		).match_with_all_resources()

		if self.skip_x_bloodweb_levels > 0:
			self.click_next_bloodweb(skip=True)
			return

		self._set_node_locations(matched_bloodweb_nodes)

		self.click_all_nodes()

	def grind(self):
		logger.init(
			'bloodweb'
			, 'Initializing grinding system'
		)

		iteration = 0

		# set strategy based on initial level
		self.get_bloodweb_level()

		while True:
			iteration += 1
			self.grind_once(iteration)

	def click_all_nodes(self):
		logger.action(
			'Grinding bloodweb:'
			, breakline=True
		)

		while self.nodes:
			self.click_next_node()

		self.click_next_bloodweb()

	def click_next_node(self):
		if not self.nodes:
			return

		node = self.nodes.pop()

		(click_x, click_y) = self.region_bloodweb.get_absolute_coordinate(
			node.center_x,
			node.center_y
		)

		delay_until_next_node = (
			self.region_bloodweb.get_distance_from_center(click_x, click_y)
			/ self.average_distance_between_two_nodes
		) * 0.180

		logger.action(
			'Clicking on \'{}\' at ({:.0f}, {:.0f}) with delay of ~{:.3f}s'
			, node.resource.path.name
			, click_x
			, click_y
			, delay_until_next_node
			, log_level=2
		)
		self._click(click_x, click_y)

		# gives enough time for the animations to end
		sleep(delay_until_next_node)

	def click_next_bloodweb(self, skip=False, level_up=False):
		logger.result(
			'Leveling up to the next prestige level'
			if level_up else
			'{} to the next bloodweb'
			, 'Skipping' if skip else 'Moving'
		)

		(center_x, center_y) = self.region_bloodweb_auto_unlock.get_center_as_region()

		self._click(center_x, center_y)

		if self.captured_bloodweb_level == 50:
			if level_up is False:
				sleep(3.5)
				# clicks twice in the center, one to grind, one to level_up
				self.click_next_bloodweb(level_up=True)
				return

			else:
				self._check_maximum_prestige()

		if level_up is False:
			self._check_maximum_level()
			# speed up animations
			sleep(0.300)
			self._click(center_x, center_y)

		sleep(4)
		self._check_bloodweb_level_metadata()

	def get_bloodweb_level(self):
		logger.init(
			'bloodweb'
			, 'Capturing bloodweb level:'
		)

		captured = False
		while not captured:
			try:
				(_, screenshot) = self.region_level.take_screenshot()
				captured_text = pytesseract.image_to_string(screenshot)
				captured_level = int(self.RE_BLOODWEB_LEVEL.search(captured_text).group(1))

				captured = True
			except:
				# if any error ocurred, especially on captured_level, then try again
				sleep(0.500)

		logger.result(
			'Identified current level: {}'
			, captured_level
		)

		self.captured_bloodweb_level = captured_level
		self._set_bloodweb_level_metadata()

	def use_bulk_spending(self):
		logger.action(
			'Bulk spending bloodweb:'
			, breakline=True
		)

		# Open UI
		(center_x, center_y) = self.region_bulk_spend.get_center_as_region()
		self._raw_click(center_x, center_y)

		logger.action(
			'Opened Bulk Spending UI'
			, log_level=2
		)

		sleep(0.300)

		# Add levels (starts in 1)
		(center_x, center_y) = self.region_bulk_spend_add_level.get_center_as_region()
		for _ in range(self.bulk_spend_x_bloodweb_levels):
			self._raw_click(center_x, center_y)
			sleep(0.200)

		logger.action(
			'Incremented \'{}\' levels to the bulk spending transaction'
			, self.bulk_spend_x_bloodweb_levels
			, log_level=2
		)

		self.bulk_spend_x_bloodweb_levels = 0

		sleep(0.500)

		# Spend
		(center_x, center_y) = self.region_bulk_spend_pay.get_center_as_region()
		self._raw_click(center_x, center_y)

		logger.action(
			'Paying bulk spending transaction'
			, log_level=2
		)

		sleep(6.5)

		# Close
		self._click(center_x, center_y)

		sleep(2)

		self._check_bloodweb_level_metadata()

	def _set_node_locations(self, nodes):
		nodes.sort(key=lambda match:
			BloodwebHandler.strategy_lambda(
				match,
				self.region_bloodweb.get_distance_from_center_with_absolute_coordinates
			)
		)
		self.nodes = nodes

	def _raw_click(self, x, y):
		pyautogui.moveTo(x, y)
		pyautogui.click()

	def _click(self, x, y):
		# sometimes the bloodweb doesn't handle the click, thus clicking thrice to guarantee
		for _ in range(2):
			pyautogui.mouseDown(x, y)
			sleep(0.250)
			pyautogui.mouseUp()

		# unselect anything that might be selected in the bloodweb (popups)
		self._raw_click(self.region_bloodweb.x, self.region_bloodweb.y)

	def _check_bloodweb_level_metadata(self):
		if self.get_bloodweb_level_after_x_levels <= 0:
			self.get_bloodweb_level()
		else:
			self.skip_x_bloodweb_levels -= 1
			self.get_bloodweb_level_after_x_levels -= 1

	def _set_bloodweb_level_metadata(self):
		captured_bloodweb_level = self.captured_bloodweb_level

		self.get_bloodweb_level_after_x_levels = 0
		self.skip_x_bloodweb_levels = 0
		self.bulk_spend_x_bloodweb_levels = 0

		if captured_bloodweb_level >= 12:
			# covers level transition: 49>50

			# checks that after grinding lvl 49, the next lvl is 50
			# lvl 50 requires clicking the center twice (grind -> level up)
			self.get_bloodweb_level_after_x_levels = 49 - captured_bloodweb_level

		elif captured_bloodweb_level == 11:
			# covers level grinding: 11
			# covers level transition: 11>12

			# skips lvl 11 (no entity)
			self.skip_x_bloodweb_levels = 1
			# checks that after grinding lvl 11, the next lvl is 12
			self.get_bloodweb_level_after_x_levels = 0

		else:
			if self.use_bulk_spend:
				if self.bulk_spend_bloodweb_level_10:
					if captured_bloodweb_level <= 10:
						self.bulk_spend_x_bloodweb_levels = 11 - captured_bloodweb_level
						# checks that after bulk spending up to lvl 12, the lvl is 12
						self.get_bloodweb_level_after_x_levels = 0
				else:
					if captured_bloodweb_level <= 8:
						self.bulk_spend_x_bloodweb_levels = 9 - captured_bloodweb_level
						# checks that after bulk spending up to lvl 10, the lvl is 10
						self.get_bloodweb_level_after_x_levels = 0
					
					elif captured_bloodweb_level == 10:
						# covers level grinding: 10
						# covers level transition: 10>11

						# checks that after grinding lvl 10, the next lvl is 11
						self.get_bloodweb_level_after_x_levels = 0
			else:
				if captured_bloodweb_level <= 10:
					# covers level grinding: 1, 2, 3, 4, 5, 6, 7, 8, 9
					# covers level transitions: 1>2, 2>3, 3>4, 4>5, 5>6, 6>7, 7>8, 8>9, 9>10

					# skips lvl 1, 2, 3, 4, 5, 6, 7, 8, 9 (no entity)
					# zeroes out on lvl 10, so it grinds correctly
					self.skip_x_bloodweb_levels = 10 - captured_bloodweb_level
					# checks that after grinding lvl 9, the next lvl is 10
					self.get_bloodweb_level_after_x_levels = self.skip_x_bloodweb_levels - 1 # (10-9)=1-1=0

		if self.skip_x_bloodweb_levels > 0:
			logger.result(
				'Skipping the next <{}> levels'
				, self.skip_x_bloodweb_levels
			)
		elif self.bulk_spend_x_bloodweb_levels > 0:
			logger.result(
				'Bulk Spending the next <{}> levels'
				, self.bulk_spend_x_bloodweb_levels + 1
			)

		logger.result(
			'Bloodweb level will be captured again after <{}> levels'
			, self.get_bloodweb_level_after_x_levels
		)

	def _check_maximum_prestige(self):
		self.maximum_prestiges -= 1

		if self.maximum_prestiges != 0:
			return

		logger.init(
			'limit'
			, 'System has hit the set maximum prestiges.'
		)
		exit()

	def _check_maximum_level(self):
		self.maximum_levels -= 1

		if self.maximum_levels != 0:
			return

		logger.init(
			'limit'
			, 'System has hit the set maximum levels.'
		)
		exit()