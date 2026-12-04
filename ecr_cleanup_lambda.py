import os
import re
import json
import logging
import boto3
from botocore.config import Config
from datetime import datetime, timezone

# --- Configuration ---
# Setup logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# AWS Clients
ecr_client = boto3.client('ecr')
ecs_client = boto3.client('ecs', config=Config(retries={'max_attempts': 10, 'mode': 'standard'}))

# --- Default Cleanup Settings (Updated: delete_unrecognized_images is now True) ---
DEFAULT_SETTINGS = {
    'production_images_to_keep': 10,
    'snapshot_images_to_keep': 20,
    'delete_unrecognized_images': True,  # CHANGED: Default is now True
    'unrecognized_images_to_keep': 0
}

# --- Regex Patterns ---
# Only matches 1.14-SNAPSHOT, 1.14-SNAPSHOT-arm64, or 1.14-SNAPSHOT-x64
SNAPSHOT_PATTERN = re.compile(r"^\d+\.\d+\-SNAPSHOT(?:-(?:arm64|x64))?$")

# Only matches 1.14, 1.14-arm64, or 1.14-x64
PRODUCTION_PATTERN = re.compile(r"^\d+\.\d+(?:-(?:arm64|x64))?$")

ECR_IMAGE_PATTERN = re.compile(r"^\d{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/(.+)$")

def parse_settings(settings_data):
    """
    Parses the repository cleanup settings from the object structure.

    If settings_data is the string "default", returns DEFAULT_SETTINGS.
    """
    if isinstance(settings_data, str) and settings_data.lower() == "default":
        return DEFAULT_SETTINGS

    if not isinstance(settings_data, dict):
        logger.error(f"Invalid settings format: expected dict or 'default', got {type(settings_data)}")
        return None

    settings = DEFAULT_SETTINGS.copy()

    settings['production_images_to_keep'] = settings_data.get('production_images_to_keep', settings['production_images_to_keep'])
    settings['snapshot_images_to_keep'] = settings_data.get('snapshot_images_to_keep', settings['snapshot_images_to_keep'])

    settings['delete_unrecognized_images'] = settings_data.get('delete_unrecognized_images', settings['delete_unrecognized_images'])
    settings['unrecognized_images_to_keep'] = settings_data.get('unrecognized_images_to_keep', settings['unrecognized_images_to_keep'])

    return settings

def get_all_repositories():
    """
    Traverses and lists all ECR repository names in the current AWS account and region.
    """
    repo_names = []
    paginator = ecr_client.get_paginator('describe_repositories')

    try:
        for page in paginator.paginate():
            for repo in page.get('repositories', []):
                repo_names.append(repo['repositoryName'])
        logger.info(f"Found {len(repo_names)} total ECR repositories.")
    except Exception as e:
        logger.error(f"Failed to list ECR repositories: {e}")

    return repo_names


def parse_image_reference(image):
    match = ECR_IMAGE_PATTERN.match(image or '')
    if not match:
        return None, None, None
    path, _, digest = match.group(1).partition('@')
    repository_name, _, tag = path.partition(':')
    if not tag and not digest:
        tag = 'latest'
    return repository_name, tag or None, digest or None


def get_images_in_use():
    digests, tags, task_definitions = set(), set(), set()
    cluster_count, task_count = 0, 0

    def add_image(image, digest=None):
        repository_name, tag, image_digest = parse_image_reference(image)
        digests.update(d for d in (digest, image_digest) if d)
        if repository_name and tag:
            tags.add((repository_name, tag))

    for page in ecs_client.get_paginator('list_clusters').paginate():
        for cluster in page.get('clusterArns', []):
            cluster_count += 1
            task_arns = []
            for task_page in ecs_client.get_paginator('list_tasks').paginate(cluster=cluster, desiredStatus='RUNNING'):
                task_arns.extend(task_page.get('taskArns', []))
            for i in range(0, len(task_arns), 100):
                response = ecs_client.describe_tasks(cluster=cluster, tasks=task_arns[i:i+100])
                failures = [f for f in response.get('failures', []) if f.get('reason') != 'MISSING']
                if failures:
                    raise RuntimeError(f"describe_tasks failed: {failures}")
                for task in response.get('tasks', []):
                    task_count += 1
                    containers = task.get('containers', [])
                    if not containers or any(not c.get('image') and not c.get('imageDigest') for c in containers):
                        task_definitions.add(task['taskDefinitionArn'])
                    for container in containers:
                        add_image(container.get('image'), container.get('imageDigest'))

    for page in ecs_client.get_paginator('list_task_definition_families').paginate(status='ACTIVE'):
        task_definitions.update(page.get('families', []))

    for task_definition in sorted(task_definitions):
        response = ecs_client.describe_task_definition(taskDefinition=task_definition)
        for container in response['taskDefinition'].get('containerDefinitions', []):
            add_image(container.get('image'))

    logger.info(f"ECS: {cluster_count} clusters, {task_count} running tasks -> {len(digests)} image digests and {len(tags)} image tags in use.")
    return digests, tags


def exclude_in_use(repository_name, images, in_use_digests, in_use_tags, category):
    to_delete = []
    for img in images:
        image_tags = [img['tag']] if img.get('tag') else img.get('tags', [])
        if img.get('digest') in in_use_digests or any((repository_name, tag) in in_use_tags for tag in image_tags):
            logger.info(f"  -> Protected {category} image (used by ECS, not deleted): {img.get('tag') or img.get('tags') or img.get('digest')}")
        else:
            to_delete.append(img)
    return to_delete


def filter_and_sort_images(repository_name):
    """
    Traverses all images in a repository, categorizes using strict patterns, and sorts them.
    """
    production_images = []
    snapshot_images = []
    uncategorized_images = []

    paginator = ecr_client.get_paginator('describe_images')
    pages = paginator.paginate(repositoryName=repository_name)

    for page in pages:
        for image in page.get('imageDetails', []):
            image_tags = image.get('imageTags', [])
            image_added_at = image.get('imagePushedAt', datetime(1970, 1, 1, tzinfo=timezone.utc))
            image_digest = image.get('imageDigest')

            assigned = False

            for tag in image_tags:
                if SNAPSHOT_PATTERN.match(tag):
                    snapshot_images.append({
                        'digest': image_digest,
                        'tag': tag,
                        'pushedAt': image_added_at
                    })
                    assigned = True
                    break

            if not assigned:
                for tag in image_tags:
                    if PRODUCTION_PATTERN.match(tag):
                        production_images.append({
                            'digest': image_digest,
                            'tag': tag,
                            'pushedAt': image_added_at
                        })
                        assigned = True
                        break

            if not assigned:
                # Untagged images (image_tags = []) land here.
                uncategorized_images.append({
                    'digest': image_digest,
                    'tags': image_tags,
                    'pushedAt': image_added_at
                })

    production_images.sort(key=lambda x: x['pushedAt'])
    snapshot_images.sort(key=lambda x: x['pushedAt'])
    uncategorized_images.sort(key=lambda x: x['pushedAt'])

    return production_images, snapshot_images, uncategorized_images


def delete_images(repository_name, images_to_delete, dry_run=True):
    """
    Deletes specified images using batch_delete_image.
    Prioritizes deletion by tag, falling back to digest for untagged images.
    """
    if not images_to_delete:
        return 0

    image_ids = []
    for img in images_to_delete:
        image_tags = img.get('tags')

        # 1. Check for a single 'tag' key (used by production/snapshot categories)
        if img.get('tag'):
            image_ids.append({'imageTag': img['tag']})

        # 2. Check for the 'tags' list (used by uncategorized, e.g., 'latest')
        elif image_tags and isinstance(image_tags, list) and image_tags:
            # Delete by the first tag found
            image_ids.append({'imageTag': image_tags[0]})

        # 3. Fallback: If untagged (empty tags list) or no valid tag found, use the digest
        elif img.get('digest'):
            image_ids.append({'imageDigest': img['digest']})

        else:
            logger.warning(f"  -> Skipping image deletion: Cannot find tag or digest for image: {img}")
            continue

    if dry_run:
        return len(image_ids)

    try:
        deleted_count = 0
        for i in range(0, len(image_ids), 100):
            batch = image_ids[i:i+100]
            response = ecr_client.batch_delete_image(
                repositoryName=repository_name,
                imageIds=batch
            )
            deleted_count += len(response.get('imageIds', []))

            if response.get('failures'):
                logger.error(f"  -> Deletion failures encountered: {response['failures']}")

        return deleted_count

    except Exception as e:
        logger.error(f"  -> Error during batch deletion: {e}")
        return 0


def lambda_handler(event, context):
    """
    Main entry point for the Lambda function.
    """
    # ----------------------------------------
    # 0. Setup and Environment Variable Parsing
    # ----------------------------------------

    settings_env_var = os.environ.get('ECR_CLEANUP_SETTINGS')
    dry_run = os.environ.get('DRY_RUN', 'false').lower() == 'true'
    scan_all_repos = os.environ.get('SCAN_ALL_REPOS', 'false').lower() == 'true'

    logger.info(f"*** Starting ECR Cleanup Lambda (DRY_RUN: {dry_run}, SCAN_ALL_REPOS: {scan_all_repos}) ***")

    # 1. Load explicit settings
    explicit_settings = {}
    if settings_env_var:
        try:
            explicit_settings = json.loads(settings_env_var)
            logger.info(f"Loaded explicit settings for {len(explicit_settings)} repositories.")
        except json.JSONDecodeError as e:
            logger.error(f"FATAL: Failed to decode ECR_CLEANUP_SETTINGS JSON. Error: {e}")

    # 2. Determine the final list of repositories to process
    cleanup_list = {}

    repo_names_to_process = explicit_settings.keys()
    if scan_all_repos:
        repo_names_to_process = get_all_repositories()

    for repo_name in repo_names_to_process:
        settings_data = explicit_settings.get(repo_name, "default")

        settings = parse_settings(settings_data)
        if settings:
            cleanup_list[repo_name] = settings

    in_use_digests, in_use_tags = get_images_in_use() if cleanup_list else (set(), set())

    total_deleted = 0

    # ----------------------------------------
    # 3. Main Traversal and Cleanup Loop
    # ----------------------------------------

    for repository_name, settings in cleanup_list.items():
        # Get settings with new names
        keep_production = settings['production_images_to_keep']
        keep_snapshot = settings['snapshot_images_to_keep']
        delete_unrecognized = settings['delete_unrecognized_images']
        keep_unrecognized = settings['unrecognized_images_to_keep']

        logger.info(f"--- Processing Repository: {repository_name} ---")
        logger.info(f"  -> Keep settings: Production={keep_production}, Snapshot={keep_snapshot}, Unrecognized Deletion={delete_unrecognized}")

        # 1. Filter, sort, and categorize images
        try:
            production, snapshot, uncategorized = filter_and_sort_images(repository_name)
        except Exception as e:
            logger.error(f"  -> Failed to list images for {repository_name}: {e}")
            logger.info("")
            continue

        # Verbose Logging (Current Counts)
        logger.info(f"  -> Current image counts: Production={len(production)}, Snapshot={len(snapshot)}, Unrecognized={len(uncategorized)}")

        # 2. Determine images to delete (oldest first) and keep (newest last)

        # Production Images Cleanup
        num_delete_production = max(0, len(production) - keep_production)
        delete_production = production[:num_delete_production]
        kept_production = production[num_delete_production:]
        delete_production = exclude_in_use(repository_name, delete_production, in_use_digests, in_use_tags, "Production")

        # Snapshot Images Cleanup
        num_delete_snapshot = max(0, len(snapshot) - keep_snapshot)
        delete_snapshot = snapshot[:num_delete_snapshot]
        kept_snapshot = snapshot[num_delete_snapshot:]
        delete_snapshot = exclude_in_use(repository_name, delete_snapshot, in_use_digests, in_use_tags, "Snapshot")

        # Log the kept production and snapshot images
        logger.info(f"  -> Keeping Production tags: {[img.get('tag') for img in kept_production]}")
        logger.info(f"  -> Keeping Snapshot tags: {[img.get('tag') for img in kept_snapshot]}")

        # Unrecognized Images Cleanup (Conditional)
        deleted_uncategorized_count = 0
        delete_uncategorized = []
        kept_uncategorized = uncategorized # Defaults to keeping all if delete_unrecognized is False

        if delete_unrecognized:
            num_delete_uncategorized = max(0, len(uncategorized) - keep_unrecognized)
            delete_uncategorized = uncategorized[:num_delete_uncategorized]
            kept_uncategorized = uncategorized[num_delete_uncategorized:]
            delete_uncategorized = exclude_in_use(repository_name, delete_uncategorized, in_use_digests, in_use_tags, "Uncategorized")

            if delete_uncategorized:
                logger.info(f"  -> Unrecognized Deletion Plan: Total={len(uncategorized)}, Keep={keep_unrecognized}, Delete={len(delete_uncategorized)}")
                # Log example of what's being deleted for safety
                if uncategorized:
                    logger.warning(f"  -> Uncategorized example tags being deleted: {[img.get('tags', 'UNTAGGED') for img in delete_uncategorized[:5]]}")

        # Log the kept uncategorized images
        logger.info(f"  -> Keeping Uncategorized images: {[img.get('tags') or img.get('digest') for img in kept_uncategorized]}")

        # 4. Execute Deletion
        deleted_prod = delete_images(repository_name, delete_production, dry_run)
        deleted_snap = delete_images(repository_name, delete_snapshot, dry_run)

        if delete_unrecognized:
            deleted_uncategorized_count = delete_images(repository_name, delete_uncategorized, dry_run)

        total_deleted += (deleted_prod + deleted_snap + deleted_uncategorized_count)

        # 5. Final Summary Log
        logger.info(f"Deleted {deleted_prod} production, {deleted_snap} snapshot, and {deleted_uncategorized_count} uncategorized images.")

        # Add blank line separator
        logger.info("")

    logger.info(f"*** ECR Cleanup finished. Total images deleted (or planned): {total_deleted} ***")

    return {"status": "success", "total_deleted": total_deleted, "dry_run": dry_run}
