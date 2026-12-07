# Updates V3: služby so 0 taskami na INACTIVE revízii

Predpoklad: V2 (`updates_v2.md`) je už v PR.

## 1. ecr_cleanup_lambda.py

Vo funkcii `get_images_in_use`, vnútri cyklu `for cluster in page.get('clusterArns', []):`.

Nájdi tieto 2 riadky (koniec spracovania bežiacich taskov, riadky 113-114):
```python
                    for container in containers:
                        add_image(container.get('image'), container.get('imageDigest'))
```

Hneď pod ne vlož (12 medzier odsadenie, na úrovni `task_arns = []`):
```python
            service_arns = []
            for service_page in ecs_client.get_paginator('list_services').paginate(cluster=cluster):
                service_arns.extend(service_page.get('serviceArns', []))
            for i in range(0, len(service_arns), 10):
                response = ecs_client.describe_services(cluster=cluster, services=service_arns[i:i+10])
                failures = [f for f in response.get('failures', []) if f.get('reason') != 'MISSING']
                if failures:
                    raise RuntimeError(f"describe_services failed: {failures}")
                for service in response.get('services', []):
                    for item in [service] + service.get('deployments', []) + service.get('taskSets', []):
                        if item.get('taskDefinition'):
                            task_definitions.add(item['taskDefinition'])
```

Výsledok má vyzerať takto:
```python
                    for container in containers:
                        add_image(container.get('image'), container.get('imageDigest'))
            service_arns = []
            for service_page in ecs_client.get_paginator('list_services').paginate(cluster=cluster):
            ...
                            task_definitions.add(item['taskDefinition'])

    for page in ecs_client.get_paginator('list_task_definitions').paginate(status='ACTIVE'):
```

## 2. ecr_repository_cleanup.tf (ECS permissions)

V ECS bloku v `additional_permissions` pridaj pod `"ecs:DescribeTasks",` dva riadky:
```hcl
              "ecs:ListServices",
              "ecs:DescribeServices",
```

Celý ECS blok má po úprave (V2 + V3) vyzerať takto:
```hcl
          {
            actions = [
              "ecs:ListClusters",
              "ecs:ListTasks",
              "ecs:DescribeTasks",
              "ecs:ListServices",
              "ecs:DescribeServices",
              "ecs:ListTaskDefinitions",
              "ecs:DescribeTaskDefinition",
            ]
            resources = ["*"]
          },
```

IAM a kód musia ísť spolu (jeden apply). Bez permissions Lambda spadne na AccessDenied ešte pred mazaním, nič nezmaže.
