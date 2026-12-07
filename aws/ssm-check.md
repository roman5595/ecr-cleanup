# Kontrola SSM association `tools_restart`

## 0. Prihlásenie

```bash
aws sso login --profile abb-prod
aws sts get-caller-identity --profile abb-prod
```

Musí ukázať správny account (ABB Verify SK).

## 1. Existuje association?

```bash
aws ssm describe-association --profile abb-prod --region us-east-1 \
  --association-id 1ad840e1-3b78-4550-bd5e-78f66828c7dc
```

- Chyba `AssociationDoesNotExist` znamená, že association je zmazaná.
- Ak vráti JSON, association existuje.

## 2. Existuje iná association s rovnakým dokumentom?

```bash
aws ssm list-associations --profile abb-prod --region us-east-1 \
  --association-filter-list key=Name,value=AWS-RebootRdsInstance
```

Ak vráti `"Associations": []`, žiadna taká nie je.

## 3. Kto ju zmazal a kedy?

```bash
aws cloudtrail lookup-events --profile abb-prod --region us-east-1 \
  --lookup-attributes AttributeKey=EventName,AttributeValue=DeleteAssociation \
  --query 'Events[].[EventTime,Username,CloudTrailEvent]' --output text
```

Hľadaj event, ktorý obsahuje `1ad840e1-3b78-4550-bd5e-78f66828c7dc`.
Ak je `Username` CI rola, podľa času nájdi job v GitLabe.

---

# Association existuje – ďalší troubleshooting

## 4. Kedy bola vytvorená a zmenená

```bash
aws ssm describe-association --profile abb-prod --region us-east-1 \
  --association-id 1ad840e1-3b78-4550-bd5e-78f66828c7dc \
  --query 'AssociationDescription.[Date,LastUpdateAssociationDate,AssociationVersion,AssociationName]' \
  --output text
```

Celý detail (všetky atribúty, napr. všetky `targets` values):

```bash
aws ssm describe-association --profile abb-prod --region us-east-1 \
  --association-id 1ad840e1-3b78-4550-bd5e-78f66828c7dc
```

História verzií (kedy sa čo menilo):

```bash
aws ssm list-association-versions --profile abb-prod --region us-east-1 \
  --association-id 1ad840e1-3b78-4550-bd5e-78f66828c7dc \
  --query 'AssociationVersions[].[AssociationVersion,CreatedDate,ScheduleExpression,Name]' \
  --output text
```

## 5. Kto ju vytvoril (CloudTrail, iba posledných 90 dní)

```bash
aws cloudtrail lookup-events --profile abb-prod --region us-east-1 \
  --lookup-attributes AttributeKey=EventName,AttributeValue=CreateAssociation \
  --query 'Events[].[EventTime,Username]' --output text
```

Plný event pre konkrétnu association (kto, odkiaľ, akým nástrojom):

```bash
aws cloudtrail lookup-events --profile abb-prod --region us-east-1 \
  --lookup-attributes AttributeKey=EventName,AttributeValue=CreateAssociation \
  --query 'Events[].CloudTrailEvent' --output text \
  | grep 1ad840e1-3b78-4550-bd5e-78f66828c7dc
```

Kto ju menil:

```bash
aws cloudtrail lookup-events --profile abb-prod --region us-east-1 \
  --lookup-attributes AttributeKey=EventName,AttributeValue=UpdateAssociation \
  --query 'Events[].[EventTime,Username]' --output text
```

- `Username` je človek → máš autora.
- `Username` je CI rola → podľa `EventTime` nájdi apply job v GitLabe (mono_infra → Build → Jobs), tam je branch a kto ho spustil.
- Prázdny výstup → association je staršia ako 90 dní, pokračuj bodom 6.

## 6. Kde je kód (v klone mono_infra)

```bash
git fetch --all
git log --all --oneline -S "tools_restart"
git log --all --oneline -S "AWS-RebootRdsInstance"
```

V ktorých branchach je commit (dosaď hash z predchádzajúceho príkazu):

```bash
git branch -r --contains <HASH>
```

Je resource v main?

```bash
git grep -n "tools_restart" origin/main
```

Atribúty zo state (ak máš lokálne prístup k state):

```bash
tofu state show aws_ssm_association.tools_restart
```

## 7. Ak má zostať a kód nie je nikde – pridať do kódu

Po pridaní musí plan pre `tools_restart` ukázať `No changes`.

```hcl
resource "aws_ssm_association" "tools_restart" {
  name                             = "AWS-RebootRdsInstance"
  association_name                 = "false" # v AWS je naozaj "false", asi chyba
  schedule_expression              = "cron(45 23 ? * SUN *)"
  apply_only_at_cron_interval      = true
  automation_target_parameter_name = "InstanceId"

  parameters = {
    AutomationAssumeRole = "arn:aws:iam::<ACCOUNT_ID>:role/abb-verify-deployment-role-prod"
    InstanceId           = "abb-tools-v2"
  }

  targets {
    key    = "ParameterValues"
    values = ["abb-tools-v2"] # over v describe-association, či tam nie je viac hodnôt
  }
}
```
