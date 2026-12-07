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
