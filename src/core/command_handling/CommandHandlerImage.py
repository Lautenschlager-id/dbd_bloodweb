from .CommandHandlerBase import CommandHandlerBase
from core.image_processing.ImageProcessorAddon import ImageProcessorAddon
from core.image_processing.ImageProcessorItem import ImageProcessorItem
from core.image_processing.ImageProcessorOffering import ImageProcessorOffering
from core.image_processing.ImageProcessorPerk import ImageProcessorPerk
from core.image_processing.ImageProcessorBox import ImageProcessorBox
from utils.enums import (
	ADDON_TYPE,
	IMAGE_PROCESSING_PARAMETER,
	IMAGE_PROCESSING_PARAMETER_TARGET,
	OFFERING_TYPE,
	PERK_TYPE
)
from utils.functions import (
	get_list_value,
	get_all_killer_names,
	get_all_perk_character_names,
	sanitize_character_name,
)
from utils.logger import logger

class CommandHandlerImage(CommandHandlerBase):
	_initialized = False

	class_mapping = {
		IMAGE_PROCESSING_PARAMETER.addon.name: {
			'class': ImageProcessorAddon,
			IMAGE_PROCESSING_PARAMETER_TARGET.all.name: None,
			IMAGE_PROCESSING_PARAMETER_TARGET.survivor.name: [
				ADDON_TYPE.SURVIVOR,
			],
			IMAGE_PROCESSING_PARAMETER_TARGET.killer.name: [
				ADDON_TYPE.KILLER,
			]
		},
		IMAGE_PROCESSING_PARAMETER.item.name: {
			'class': ImageProcessorItem,
			IMAGE_PROCESSING_PARAMETER_TARGET.all.name: None,
			'': [None]
		},
		IMAGE_PROCESSING_PARAMETER.offering.name: {
			'class': ImageProcessorOffering,
			IMAGE_PROCESSING_PARAMETER_TARGET.all.name: None,
			IMAGE_PROCESSING_PARAMETER_TARGET.killer.name: [
				OFFERING_TYPE.ALL,
				OFFERING_TYPE.KILLER,
			],
			IMAGE_PROCESSING_PARAMETER_TARGET.survivor.name: [
				OFFERING_TYPE.ALL,
				OFFERING_TYPE.SURVIVOR,
			]
		},
		IMAGE_PROCESSING_PARAMETER.perk.name: {
			'class': ImageProcessorPerk,
			IMAGE_PROCESSING_PARAMETER_TARGET.all.name: None,
			IMAGE_PROCESSING_PARAMETER_TARGET.survivor.name: [
				PERK_TYPE.SURVIVOR,
			],
			IMAGE_PROCESSING_PARAMETER_TARGET.killer.name: [
				PERK_TYPE.KILLER,
			]
		},
		IMAGE_PROCESSING_PARAMETER.box.name: {
			'class': ImageProcessorBox,
			IMAGE_PROCESSING_PARAMETER_TARGET.all.name: None,
			'': [None]
		}
	}

	@staticmethod
	def get_full_command():
		return '--image'

	@staticmethod
	def get_short_command():
		return '-i'

	@staticmethod
	def get_help_message():
		return (
			'{full_command}: Processes raw images to be used in the grinding system.'
			'\n'
				'\t>> Syntax:'
					'\n\t\t{full_command}'
					'\n\t\t{full_command} <type>'
					'\n\t\t{full_command} <type> <target>'
					'\n\t\t{full_command} <type> <character_name>'
					'\n\t\t{full_command} <type> <target> <character_name>'
			'\n\n'
				'\t>> Available types:'
					'\n\t\t{types}'
			'\n\n'
				'\t>> Available targets:'
					'\n\t\t{targets}'
			'\n\n'
				'\t>> Usage:'
					'\n\t\t{full_command} addon killer'
					'\n\t\t{full_command} addon trapper'
					'\n\t\t{full_command} addon killer trapper'
					'\n\t\t{full_command} perk all'
					'\n\t\t{full_command} perk survivor'
					'\n\t\t{full_command} perk ace visconti'
					'\n\t\t{full_command} perk survivor ace_visconti'
					'\n\t\t{full_command} all'
		).format(
			full_command=CommandHandlerImage.get_full_command(),
			types='\n\t\t'.join([
				f'{type.name} => {type.value}'
				for type in IMAGE_PROCESSING_PARAMETER
			]),
			targets='\n\t\t'.join([
				f'{target.name} => {target.value}'
				for target in IMAGE_PROCESSING_PARAMETER_TARGET
			])
		)

	@staticmethod
	def get_argument_parameter_info():
		return {
			'type': str,
			'nargs': '*'
		}

	@classmethod
	def complete_class_mapping(cls):
		str_all = IMAGE_PROCESSING_PARAMETER_TARGET.all.name
		ignore = ['class', str_all]

		for mapping in cls.class_mapping.values():
			ref_class = mapping['class']
			ls_all = []

			for arg_enum, param_enum_ls in mapping.items():
				if arg_enum in ignore: continue

				mapping[arg_enum] = (
					lambda
						character_name=None,
						arg_enum=arg_enum,
						param_enum_ls=param_enum_ls,
						ref_class=ref_class:
					[
						(
							ref_class(param_enum)
							if character_name is None
							else ref_class(param_enum, character_name)
						).process_all_images()
						for param_enum in param_enum_ls
					]
				)

				ls_all += param_enum_ls

			mapping[str_all] = (
				lambda
					killer_name=None,
					ls_all=list(set(ls_all)),
					ref_class=ref_class:
				[
					(
						ref_class(param_enum)
						if param_enum is not None
						else ref_class()
					).process_all_images()
					for param_enum in ls_all
				]
			)

		cls.class_mapping[str_all] = {
			str_all: (
				lambda
					killer_name=None:
				[
					mapping[str_all]()
					for key, mapping in cls.class_mapping.items()
						if key != str_all
				]
			)
		}

	@classmethod
	def initialize(cls):
		cls.complete_class_mapping()

	def __new__(cls, *args, **kwargs):
		if cls._initialized is False:
			cls._initialized = True
			cls.initialize()
		return super().__new__(cls)

	def sanitize_arg(self):
		super().sanitize_arg()

		arg_type = self.args[0]
		if not IMAGE_PROCESSING_PARAMETER.any_matching(arg_type, is_key=True):
			logger.result('Bad parameter:')
			logger.detail(
				'No such <type> \'{}\'. '
				'Type \'{}\' to learn more.'
				, arg_type
				, self.__class__.get_short_command()
			)
			return

		if arg_type not in [
			IMAGE_PROCESSING_PARAMETER.addon.name,
			IMAGE_PROCESSING_PARAMETER.offering.name,
			IMAGE_PROCESSING_PARAMETER.perk.name,
		]:
			return [arg_type, IMAGE_PROCESSING_PARAMETER_TARGET.all.name, None]

		arg_target_or_name = get_list_value(self.args, 1, IMAGE_PROCESSING_PARAMETER_TARGET.all.name)
		is_valid_target = IMAGE_PROCESSING_PARAMETER_TARGET.any_matching(arg_target_or_name, is_key=True)

		if is_valid_target:
			arg_target = arg_target_or_name
			raw_name_parts = self.args[2:]
		elif arg_type in [
			IMAGE_PROCESSING_PARAMETER.addon.name,
			IMAGE_PROCESSING_PARAMETER.perk.name,
		]:
			arg_target = None
			raw_name_parts = self.args[1:]
		else:
			logger.result('Bad parameter:')
			logger.detail(
				'No such <target> \'{}\'. '
				'Type \'{}\' to learn more.'
				, arg_target_or_name
				, self.__class__.get_short_command()
			)
			return

		raw_character_input = ' '.join(raw_name_parts) if raw_name_parts else None
		raw_character_name = (
			sanitize_character_name(raw_character_input)
			if raw_character_input is not None
			else None
		)
		if raw_character_name == IMAGE_PROCESSING_PARAMETER_TARGET.all.name:
			raw_character_name = None

		arg_character_name = None
		if arg_type == IMAGE_PROCESSING_PARAMETER.addon.name:
			if arg_target is None:
				arg_target = IMAGE_PROCESSING_PARAMETER_TARGET.killer.name

			if arg_target == IMAGE_PROCESSING_PARAMETER_TARGET.killer.name and raw_character_name is not None:
				killer_name = sanitize_character_name(raw_character_input, strip_the=True)
				if not self._validate_character_name(killer_name, get_all_killer_names(), 'killer'):
					return
				arg_character_name = killer_name

		elif arg_type == IMAGE_PROCESSING_PARAMETER.perk.name:
			if arg_target is None and raw_character_name is not None:
				for candidate_target in [
					IMAGE_PROCESSING_PARAMETER_TARGET.killer.name,
					IMAGE_PROCESSING_PARAMETER_TARGET.survivor.name,
				]:
					candidate_name = sanitize_character_name(
						raw_character_input,
						strip_the=(candidate_target == IMAGE_PROCESSING_PARAMETER_TARGET.killer.name),
					)
					if candidate_name in get_all_perk_character_names(candidate_target):
						arg_target = candidate_target
						arg_character_name = candidate_name
						break

				if arg_target is None:
					logger.result('Bad parameter:')
					logger.detail(
						'No such <target> or <character_name> \'{}\'. '
						'Type \'{}\' to learn more.'
						, raw_character_input
						, self.__class__.get_short_command()
					)
					return

			elif (
				arg_target in [
					IMAGE_PROCESSING_PARAMETER_TARGET.killer.name,
					IMAGE_PROCESSING_PARAMETER_TARGET.survivor.name,
				]
				and raw_character_name is not None
			):
				candidate_name = sanitize_character_name(
					raw_character_input,
					strip_the=(arg_target == IMAGE_PROCESSING_PARAMETER_TARGET.killer.name),
				)
				if not self._validate_character_name(
					candidate_name,
					get_all_perk_character_names(arg_target),
					'character',
				):
					return
				arg_character_name = candidate_name

		return [arg_type, arg_target, arg_character_name]

	def _validate_character_name(self, character_name, valid_names, label):
		if character_name in valid_names:
			return True

		logger.result('Bad parameter:')
		logger.detail(
			'No such <{}_name> \'{}\'.'
			, label
			, character_name
		)
		logger.detail(
			'Available {}s:'
				'\n\t\t\t{}'
			, label
			, '\n\t\t\t'.join(valid_names)
			, breakline=True
		)
		return False

	def run(self):
		sanitized_arg = super().run()
		self.class_mapping[sanitized_arg[0]][sanitized_arg[1]](sanitized_arg[2])
