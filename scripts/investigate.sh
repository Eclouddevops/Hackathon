#!/usr/bin/env bash
###############################################################################
# investigate.sh - Quick ECS task failure investigation
#
# Usage:
#   ./scripts/investigate.sh <cluster> [service]
#
# Examples:
#   ./scripts/investigate.sh ecs-sre-assistant-dev
#   ./scripts/investigate.sh ecs-sre-assistant-dev ecs-sre-assistant-dev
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

if [[ -z "$CLUSTER" ]]; then
    echo -e "${RED}Error: Cluster name required${NC}"
    echo "Usage: $0 <cluster-name> [service-name]"
    exit 1
fi

echo -e "${CYAN}=============================================${NC}"
echo -e "${CYAN}  ECS Task Failure Investigation${NC}"
echo -e "${CYAN}=============================================${NC}"
echo ""
echo -e "  Cluster: ${GREEN}${CLUSTER}${NC}"
[[ -n "$SERVICE" ]] && echo -e "  Service: ${GREEN}${SERVICE}${NC}"
echo ""

# Build list-tasks command
LIST_CMD="aws ecs list-tasks --cluster $CLUSTER --desired-status STOPPED"
[[ -n "$SERVICE" ]] && LIST_CMD="$LIST_CMD --service-name $SERVICE"

# Get stopped tasks
echo -e "${YELLOW}[1/4] Fetching stopped tasks...${NC}"
TASK_ARNS=$($LIST_CMD --query 'taskArns' --output text 2>/dev/null) || {
    echo -e "${RED}Error: Could not list tasks. Check credentials and cluster name.${NC}"
    exit 1
}

if [[ -z "$TASK_ARNS" || "$TASK_ARNS" == "None" ]]; then
    echo -e "${GREEN}No stopped tasks found. All clear!${NC}"
    exit 0
fi

# Count tasks
TASK_COUNT=$(echo "$TASK_ARNS" | wc -w)
echo -e "  Found ${YELLOW}${TASK_COUNT}${NC} stopped task(s)"

# Describe stopped tasks (limit to 10)
echo -e "\n${YELLOW}[2/4] Analyzing task failures...${NC}"
TASK_LIST=$(echo "$TASK_ARNS" | tr '\t' ' ' | cut -d' ' -f1-10)

aws ecs describe-tasks \
    --cluster "$CLUSTER" \
    --tasks $TASK_LIST \
    --query 'tasks[].{
        TaskId: taskArn,
        StopReason: stoppedReason,
        StopCode: stopCode,
        StoppedAt: stoppedAt,
        StartedAt: startedAt,
        LaunchType: launchType,
        ExitCodes: containers[?exitCode!=`0`].{name:name,exitCode:exitCode,reason:reason}
    }' \
    --output table 2>/dev/null

# Get service events if service specified
if [[ -n "$SERVICE" ]]; then
    echo -e "\n${YELLOW}[3/4] Recent service events...${NC}"
    aws ecs describe-services \
        --cluster "$CLUSTER" \
        --services "$SERVICE" \
        --query 'services[0].events[:10].{Time:createdAt,Message:message}' \
        --output table 2>/dev/null
else
    echo -e "\n${DIM}[3/4] Skipping service events (no service specified)${NC}"
fi

# Check for common patterns
echo -e "\n${YELLOW}[4/4] Pattern analysis...${NC}"
echo ""

# Extract stop reasons
STOP_REASONS=$(aws ecs describe-tasks \
    --cluster "$CLUSTER" \
    --tasks $TASK_LIST \
    --query 'tasks[].stoppedReason' \
    --output text 2>/dev/null)

# Check for common issues
if echo "$STOP_REASONS" | grep -qi "OutOfMemory"; then
    echo -e "  ${RED}[OOM]${NC} Out of Memory detected - increase task memory allocation"
fi
if echo "$STOP_REASONS" | grep -qi "CannotPull"; then
    echo -e "  ${RED}[IMAGE]${NC} Image pull failure - check ECR permissions and image URI"
fi
if echo "$STOP_REASONS" | grep -qi "CannotStart"; then
    echo -e "  ${RED}[START]${NC} Container start failure - check entrypoint/command and env vars"
fi
if echo "$STOP_REASONS" | grep -qi "HealthCheck"; then
    echo -e "  ${RED}[HEALTH]${NC} Health check failure - check health check config and app startup time"
fi
if echo "$STOP_REASONS" | grep -qi "Essential"; then
    echo -e "  ${RED}[EXIT]${NC} Essential container exited - check application logs for crash reason"
fi
if echo "$STOP_REASONS" | grep -qi "ServiceScheduler"; then
    echo -e "  ${YELLOW}[DEPLOY]${NC} Service scheduler stopped task - likely a normal deployment event"
fi

echo ""
echo -e "${CYAN}For detailed investigation, use the Python tool:${NC}"
echo "  python -m app.main investigate --cluster $CLUSTER${SERVICE:+ --service $SERVICE}"
