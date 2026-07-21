#!/usr/bin/env bash
###############################################################################
# rollback.sh - Rollback an ECS service to a previous task definition
#
# Usage:
#   ./scripts/rollback.sh <cluster> <service> [revision]
#
# If revision is not specified, rolls back to the previous version.
#
# Examples:
#   ./scripts/rollback.sh ecs-sre-assistant-dev ecs-sre-assistant-dev
#   ./scripts/rollback.sh ecs-sre-assistant-dev ecs-sre-assistant-dev 5
###############################################################################

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
DIM='\033[2m'
NC='\033[0m'

CLUSTER="${1:-}"
SERVICE="${2:-}"
TARGET_REVISION="${3:-}"

if [[ -z "$CLUSTER" || -z "$SERVICE" ]]; then
    echo -e "${RED}Error: Missing required arguments${NC}"
    echo "Usage: $0 <cluster-name> <service-name> [task-def-revision]"
    echo ""
    echo "If revision is omitted, rolls back to the previous version."
    exit 1
fi

echo -e "${CYAN}=============================================${NC}"
echo -e "${CYAN}  ECS Service Rollback${NC}"
echo -e "${CYAN}=============================================${NC}"
echo ""

# Get current task definition
CURRENT_TD=$(aws ecs describe-services \
    --cluster "$CLUSTER" \
    --services "$SERVICE" \
    --query 'services[0].taskDefinition' \
    --output text 2>/dev/null) || {
    echo -e "${RED}Error: Could not describe service${NC}"
    exit 1
}

CURRENT_FAMILY=$(echo "$CURRENT_TD" | sed 's|.*/||' | cut -d: -f1)
CURRENT_REVISION=$(echo "$CURRENT_TD" | sed 's|.*/||' | cut -d: -f2)

echo -e "  Current Task Definition: ${YELLOW}${CURRENT_FAMILY}:${CURRENT_REVISION}${NC}"

# Determine target revision
if [[ -z "$TARGET_REVISION" ]]; then
    # Default to previous revision
    TARGET_REVISION=$((CURRENT_REVISION - 1))
    
    if [[ "$TARGET_REVISION" -lt 1 ]]; then
        echo -e "${RED}Error: No previous revision available (current is revision 1)${NC}"
        exit 1
    fi
fi

TARGET_TD="${CURRENT_FAMILY}:${TARGET_REVISION}"
echo -e "  Target Task Definition:  ${GREEN}${TARGET_TD}${NC}"
echo ""

# Verify target task definition exists
echo -e "${YELLOW}Verifying target task definition...${NC}"
TD_STATUS=$(aws ecs describe-task-definition \
    --task-definition "$TARGET_TD" \
    --query 'taskDefinition.status' \
    --output text 2>/dev/null) || {
    echo -e "${RED}Error: Task definition ${TARGET_TD} not found${NC}"
    echo ""
    echo "Available revisions:"
    aws ecs list-task-definitions \
        --family-prefix "$CURRENT_FAMILY" \
        --status ACTIVE \
        --query 'taskDefinitionArns[-5:]' \
        --output table 2>/dev/null
    exit 1
}

if [[ "$TD_STATUS" != "ACTIVE" ]]; then
    echo -e "${RED}Error: Task definition ${TARGET_TD} is ${TD_STATUS} (not ACTIVE)${NC}"
    exit 1
fi

echo -e "  ${GREEN}Task definition is valid and ACTIVE${NC}"
echo ""

# Show diff between current and target
echo -e "${YELLOW}Changes (target vs current):${NC}"
echo ""

CURRENT_IMAGE=$(aws ecs describe-task-definition \
    --task-definition "$CURRENT_TD" \
    --query 'taskDefinition.containerDefinitions[0].image' \
    --output text 2>/dev/null)

TARGET_IMAGE=$(aws ecs describe-task-definition \
    --task-definition "$TARGET_TD" \
    --query 'taskDefinition.containerDefinitions[0].image' \
    --output text 2>/dev/null)

if [[ "$CURRENT_IMAGE" != "$TARGET_IMAGE" ]]; then
    echo -e "  Image: ${RED}${CURRENT_IMAGE}${NC} -> ${GREEN}${TARGET_IMAGE}${NC}"
else
    echo -e "  Image: ${DIM}unchanged (${CURRENT_IMAGE})${NC}"
fi

CURRENT_CPU=$(aws ecs describe-task-definition \
    --task-definition "$CURRENT_TD" \
    --query 'taskDefinition.cpu' \
    --output text 2>/dev/null)

TARGET_CPU=$(aws ecs describe-task-definition \
    --task-definition "$TARGET_TD" \
    --query 'taskDefinition.cpu' \
    --output text 2>/dev/null)

if [[ "$CURRENT_CPU" != "$TARGET_CPU" ]]; then
    echo -e "  CPU:   ${RED}${CURRENT_CPU}${NC} -> ${GREEN}${TARGET_CPU}${NC}"
fi

CURRENT_MEM=$(aws ecs describe-task-definition \
    --task-definition "$CURRENT_TD" \
    --query 'taskDefinition.memory' \
    --output text 2>/dev/null)

TARGET_MEM=$(aws ecs describe-task-definition \
    --task-definition "$TARGET_TD" \
    --query 'taskDefinition.memory' \
    --output text 2>/dev/null)

if [[ "$CURRENT_MEM" != "$TARGET_MEM" ]]; then
    echo -e "  Memory: ${RED}${CURRENT_MEM}${NC} -> ${GREEN}${TARGET_MEM}${NC}"
fi

echo ""

# Confirm rollback
read -r -p "Proceed with rollback to ${TARGET_TD}? [y/N] " response
if [[ ! "$response" =~ ^[yY]$ ]]; then
    echo -e "${YELLOW}Rollback cancelled.${NC}"
    exit 0
fi

# Execute rollback
echo -e "\n${YELLOW}Rolling back service...${NC}"
aws ecs update-service \
    --cluster "$CLUSTER" \
    --service "$SERVICE" \
    --task-definition "$TARGET_TD" \
    --query 'service.{taskDef:taskDefinition,desiredCount:desiredCount,deployments:deployments[].{status:status,rolloutState:rolloutState}}' \
    --output table 2>/dev/null

echo -e "\n${GREEN}Rollback initiated! Service updating to ${TARGET_TD}${NC}"
echo ""
echo -e "${CYAN}Monitor the rollback:${NC}"
echo "  aws ecs wait services-stable --cluster $CLUSTER --services $SERVICE"
echo "  aws ecs describe-services --cluster $CLUSTER --services $SERVICE --query 'services[0].events[:5]' --output table"
