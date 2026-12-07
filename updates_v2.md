# Updates V2

## ecr_cleanup_lambda.py

Riadky 116-117 (v `get_images_in_use`, za cyklom cez clustre, pred `for task_definition in sorted(task_definitions):`).

Nahradiť:
```python
    for page in ecs_client.get_paginator('list_task_definition_families').paginate(status='ACTIVE'):
        task_definitions.update(page.get('families', []))
```

Za:
```python
    for page in ecs_client.get_paginator('list_task_definitions').paginate(status='ACTIVE'):
        task_definitions.update(page.get('taskDefinitionArns', []))
```

## ecr_repository_cleanup.tf (ECS permissions)

V bloku s ECS akciami v `additional_permissions` nahradiť:
```hcl
              "ecs:ListTaskDefinitionFamilies",
```

Za:
```hcl
              "ecs:ListTaskDefinitions",
```
