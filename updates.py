from botocore.config import Config


ecs_client = boto3.client('ecs', config=Config(retries={'max_attempts': 10, 'mode': 'standard'}))


ECR_IMAGE_PATTERN = re.compile(r"^\d{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/(.+)$")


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


    in_use_digests, in_use_tags = get_images_in_use() if cleanup_list else (set(), set())


        delete_production = exclude_in_use(repository_name, delete_production, in_use_digests, in_use_tags, "Production")


        delete_snapshot = exclude_in_use(repository_name, delete_snapshot, in_use_digests, in_use_tags, "Snapshot")


            delete_uncategorized = exclude_in_use(repository_name, delete_uncategorized, in_use_digests, in_use_tags, "Uncategorized")
