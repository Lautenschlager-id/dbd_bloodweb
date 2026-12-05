from datetime import datetime
import jsonschema
import os
from pathlib import Path
import pyautogui
import re

from .enums import RESOURCE_DIRECTORY

def get_all_character_names(resource_type, target_type):
	base_path = (
		RESOURCE_DIRECTORY.RAW_RESOURCE.full_path
			.joinpath(resource_type)
			.joinpath(target_type)
	)
	if not base_path.exists():
		return []

	return [
		entry.name
		for entry in base_path.iterdir()
		if entry.is_dir()
	]

def get_all_killer_names():
	return get_all_character_names('addon', 'killer')

def get_all_perk_character_names(perk_type):
	return get_all_character_names('perk', perk_type)

def get_list_value(array, index, default=None):
	try:
		return array[index]
	except:
		return default

def create_directory(parent_directory, directory_name):
	directory = f'{parent_directory}\\{directory_name}'
	os.makedirs(directory, exist_ok=True)
	return directory

def create_timestamp_directory(parent_directory):
	timestamp = datetime.now().strftime('%Y-%m-%dT%H-%M-%S.%f')
	return create_directory(parent_directory, timestamp)

def get_last_directory(parent_directory):
	parent_path = Path(parent_directory)

	directories = [
		dir for dir in parent_path.iterdir()
	]

	if not directories:
		return None

	last_directory = max(directories, key=lambda dir: dir.stat().st_ctime)
	return last_directory

def set_text_to_camel_case(content, separator=''):
		words = re.split(r'[\s_]+', content)
		return words[0].lower() + separator.join(word.capitalize() for word in words[1:])

def set_text_to_pascal_case(content, separator=''):
	words = re.split(r'[^a-z\d]', content.lower())
	return separator.join(word.capitalize() for word in words if word)

def sanitize_character_name(content, strip_the=False):
	content_name = set_text_to_pascal_case(content, separator=' ').lower()

	if strip_the and content_name.startswith('the '):
		content_name = content_name[4:]

	return content_name.replace(' ', '_')

def take_screenshot(region=None, save_path=None):
	screenshot = pyautogui.screenshot(region=region)

	if save_path is not None:
		screenshot.save(save_path)

	return (save_path, screenshot)

def extend_jsonschema_with_default_fields(validator_class):
	validate_properties = validator_class.VALIDATORS["properties"]

	def set_defaults(validator, properties, instance, schema):
		for property, subschema in properties.items():
			if "default" in subschema:
				instance.setdefault(property, subschema["default"])

		for error in validate_properties(
			validator, properties, instance, schema,
		):
			yield error

	return jsonschema.validators.extend(
		validator_class, {"properties" : set_defaults},
	)

jsonschema_with_default = extend_jsonschema_with_default_fields(jsonschema.Draft202012Validator)
