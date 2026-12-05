import re
from sys import exit

from .ImageProcessorBase import ImageProcessorBase
from utils.enums import (
	FILE_EXTENSION,
	IMAGE_PROCESSING_PARAMETER_TARGET,
	PERK_TYPE,
	RESOURCE_DIRECTORY,
)
from utils.functions import get_all_perk_character_names
from utils.logger import logger
from utils.ResolutionAdapter import ResolutionAdapter

class ImageProcessorPerk(ImageProcessorBase):
	@property
	def path_resource_icon_base(self):
		path = (
			RESOURCE_DIRECTORY.RAW_RESOURCE.full_path
				.joinpath('perk')
				.joinpath(self.type)
		)

		if self.character_name is not None:
			path = path.joinpath(self.character_name)

		return path

	@property
	def path_resource_icon_processed(self):
		return (
			RESOURCE_DIRECTORY.PROCESSED_RESOURCE.full_path
				.joinpath('perk')
				.joinpath(self.type)
		)

	@property
	def path_background_template_base(self):
		return (
			RESOURCE_DIRECTORY.TEMPLATE.full_path
				.joinpath('perk')
		)

	@property
	def resource_icon_width(self):
		return ResolutionAdapter.get_width(93)

	@property
	def path_side_icon_template_base(self):
		return (
			self.path_background_template_base
				.joinpath('side')
		)

	@property
	def side_icon_position(self):
		gravity = 'center'
		offset = '+0'
		return (gravity, offset)

	@property
	def apply_resources_from_one_template_to_all_templates(self):
		return True

	def __init__(self, type, character_name=None):
		type = str(type)

		if character_name == IMAGE_PROCESSING_PARAMETER_TARGET.all.name:
			character_name = None

		logger.init(
			'image'
			, 'Initialized {} <{}, {}>'
			, self.class_name
			, type
			, character_name
		)

		if not PERK_TYPE.any_matching(type):
			logger.result(
				'Invalid perk type \'{}\''
				, type
			)
			exit()

		if character_name is not None:
			character_name = str(character_name)

			characters = get_all_perk_character_names(type)
			if character_name not in characters:
				logger.result('Bad parameter:')
				logger.detail(
					'Invalid character name \'{}\'.'
					, character_name
				)
				logger.detail(
					'Available characters:'
						'\n\t\t\t{}'
					, '\n\t\t\t'.join(characters)
					, breakline=True
				)
				exit()

		self.type = type
		self.character_name = character_name
		super().__init__()

	def process_all_images(self):
		self._cleanup_existing_processed_files()
		super().process_all_images()

	def _cleanup_existing_processed_files(self):
		if not self.path_resource_icon_processed.exists():
			return

		pattern_str = FILE_EXTENSION.PROCESSED_RESOURCE.as_unix_filename_pattern

		if self.character_name is None:
			for file in self.path_resource_icon_processed.glob(f'template_*/{pattern_str}'):
				file.unlink(missing_ok=True)
			return

		stems = {
			file.stem
			for file in self.path_resource_icon_base.rglob(
				FILE_EXTENSION.RAW_RESOURCE.as_unix_filename_pattern
			)
		}
		if not stems:
			return

		stem_regex = re.compile(
			rf'^(?:{"|".join(re.escape(s) for s in stems)})(?: \(\d+\))?$',
			re.IGNORECASE
		)
		for file in self.path_resource_icon_processed.glob(f'template_*/{pattern_str}'):
			if stem_regex.match(file.stem):
				file.unlink(missing_ok=True)

	def _evaluate_custom_resource_icon_template(self,
		path_resource_icon,
		custom_output_template_id
	):
		template_id = custom_output_template_id or '1'
		return (
			RESOURCE_DIRECTORY.RAW_RESOURCE.full_path
				.joinpath('perk')
				.joinpath(self.type)
				.joinpath(f'template_{template_id}')
				.joinpath(path_resource_icon.name)
		)
