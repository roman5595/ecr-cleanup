        statements = [
          {
            actions = [
              "logs:CreateLogGroup",
              "logs:CreateLogStream",
              "logs:PutLogEvents"
            ]
            resources = ["*"]
          },
          {
            actions = [
              "ecr:DescribeRepositories",
              "ecr:ListImages",
              "ecr:DescribeImages",
              "ecr:BatchDeleteImage",
            ]
            resources = ["*"]
          },
          {
            actions = [
              "ecs:ListClusters",
              "ecs:ListTasks",
              "ecs:DescribeTasks",
              "ecs:ListTaskDefinitionFamilies",
              "ecs:DescribeTaskDefinition",
            ]
            resources = ["*"]
          },
          {
            actions = [
              "lambda:InvokeFunction",
            ]
            resources = ["arn:aws:lambda:us-east-1:${each.value.account_id}:function:${local.ecr_cleanup_lambda_name}"] # self
          }
        ]
