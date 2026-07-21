#!/usr/bin/env bash
###############################################################################
# health-check.sh - Comprehensive ECS service health check
#
# Usage:
#   ./scripts/health-check.sh <cluster> <service>
#
# Examples:
#   ./scripts/health-check.sh ecs-sre-assistant-dev ecs-sre-assistant-dev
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

if [[ -z "$CLUSTER" || -z "$SERVICE" ]]; then
    echo -e "${RED}Error: Missing required arguments${NC}"
    echo "Usage: $0 <cluster-name> <service-name>"
    exit 1
fi

echo -e "${CYAN}=============================================${NC}"
echo -e "${CYAN}  ECS Service Health Check${NC}"
echo -e "${CYAN}=============================================${NC}"
echo ""
echo -e "  Cluster: ${GREEN}${CLUSTER}${NC}"
echo -e "  Service: ${GREEN}${SERVICE}${NC}"
echo -e "  Time:    ${DIM}$(date -u '+%Y-%m-%d %H:%M:%S UTC')${NC}"
echo ""

# Overall status
OVERALL_HEALTHY=true

# 1. Service Status
echo -e "${YELLOW}[1/6] Service Status${NC}"
SERVICE_INFO=$(aws ecs describe-services \
    --cluster "$CLUSTER" \
    --services "$SERVICE" \
    --query 'services[0]' \
    --output json 2>/dev/null) || {
    echo -e "  ${RED}FAIL - Could not describe service${NC}"
    exit 1
}

DESIRED=$(echo "$SERVICE_INFO" | python3 -c "import sys,json; print(json.load(sys.stdin)['desiredCount'])")
RUNNING=$(echo "$SERVICE_INFO" | python3 -c "import sys,json; print(json.load(sys.stdin)['runningCount'])")
PENDING=$(echo "$SERVICE_INFO" | python3 -c "import sys,json; print(json.load(sys.stdin)['pendingCount'])")
STATUS=$(echo "$SERVICE_INFO" | python3 -c "import sys,json; print(json.load(sys.stdin)['status'])")

if [[ "$RUNNING" -eq "$DESIRED" && "$PENDING" -eq 0 ]]; then
    echo -e "  ${GREEN}PASS${NC} - Running: $RUNNING/$DESIRED (Pending: $PENDING)"
else
    echo -e "  ${RED}FAIL${NC} - Running: $RUNNING/$DESIRED (Pending: $PENDING)"
    OVERALL_HEALTHY=false
fi

# 2. Deployment Status
echo -e "\n${YELLOW}[2/6] Deployment Status${NC}"
DEPLOY_COUNT=$(echo "$SERVICE_INFO" | python3 -c "import sys,json; print(len(json.load(sys.stdin)['deployments']))")
PRIMARY_ROLLOUT=$(echo "$SERVICE_INFO" | python3 -c "import sys,json; d=json.load(sys.stdin)['deployments']; print(next((x.get('rolloutState','N/A') for x in d if x['status']=='PRIMARY'),'N/A'))")

if [[ "$DEPLOY_COUNT" -eq 1 && "$PRIMARY_ROLLOUT" == "COMPLETED" ]]; then
    echo -e "  ${GREEN}PASS${NC} - Single deployment, rollout completed"
elif [[ "$DEPLOY_COUNT" -gt 1 ]]; then
    echo -e "  ${YELLOW}WARN${NC} - ${DEPLOY_COUNT} active deployments (rolling update in progress)"
else
    echo -e "  ${YELLOW}INFO${NC} - Rollout state: ${PRIMARY_ROLLOUT}"
fi

# 3. Task Health
echo -e "\n${YELLOW}[3/6] Task Health${NC}"
RUNNING_TASKS=$(aws ecs list-tasks \
    --cluster "$CLUSTER" \
    --service-name "$SERVICE" \
    --desired-status RUNNING \
    --query 'taskArns' \
    --output text 2>/dev/null)

if [[ -n "$RUNNING_TASKS" && "$RUNNING_TASKS" != "None" ]]; then
    TASK_DETAILS=$(aws ecs describe-tasks \
        --cluster "$CLUSTER" \
        --tasks $RUNNING_TASKS \
        --query 'tasks[].{health:healthStatus,connectivity:connectivity,lastStatus:lastStatus}' \
        --output text 2>/dev/null)
    
    HEALTHY_COUNT=$(echo "$TASK_DETAILS" | grep -c "HEALTHY" || true)
    UNHEALTHY_COUNT=$(echo "$TASK_DETAILS" | grep -c "UNHEALTHY" || true)
    UNKNOWN_COUNT=$(echo "$TASK_DETAILS" | grep -c "UNKNOWN" || true)
    
    if [[ "$UNHEALTHY_COUNT" -gt 0 ]]; then
        echo -e "  ${RED}FAIL${NC} - Healthy: $HEALTHY_COUNT, Unhealthy: $UNHEALTHY_COUNT, Unknown: $UNKNOWN_COUNT"
        OVERALL_HEALTHY=false
    elif [[ "$UNKNOWN_COUNT" -gt 0 ]]; then
        echo -e "  ${YELLOW}WARN${NC} - Healthy: $HEALTHY_COUNT, Unknown: $UNKNOWN_COUNT"
    else
        echo -e "  ${GREEN}PASS${NC} - All $HEALTHY_COUNT tasks healthy"
    fi
else
    echo -e "  ${RED}FAIL${NC} - No running tasks found"
    OVERALL_HEALTHY=false
fi

# 4. Recent Errors in Events
echo -e "\n${YELLOW}[4/6] Service Events (errors)${NC}"
ERROR_EVENTS=$(echo "$SERVICE_INFO" | python3 -c "
import sys, json
events = json.load(sys.stdin).get('events', [])[:10]
errors = [e['message'] for e in events if 'unable' in e['message'].lower() or 'failed' in e['message'].lower() or 'error' in e['message'].lower()]
for e in errors[:3]:
    print(e[:100])
" 2>/dev/null)

if [[ -z "$ERROR_EVENTS" ]]; then
    echo -e "  ${GREEN}PASS${NC} - No error events in recent history"
else
    echo -e "  ${YELLOW}WARN${NC} - Error events detected:"
    echo "$ERROR_EVENTS" | while read -r line; do
        echo -e "    ${DIM}$line${NC}"
    done
fi

# 5. CloudWatch Alarms
echo -e "\n${YELLOW}[5/6] CloudWatch Alarms${NC}"
ALARM_STATE=$(aws cloudwatch describe-alarms \
    --alarm-name-prefix "${SERVICE}" \
    --state-value ALARM \
    --query 'MetricAlarms[].AlarmName' \
    --output text 2>/dev/null || echo "")

if [[ -z "$ALARM_STATE" || "$ALARM_STATE" == "None" ]]; then
    echo -e "  ${GREEN}PASS${NC} - No active alarms"
else
    echo -e "  ${RED}FAIL${NC} - Active alarms:"
    echo "$ALARM_STATE" | tr '\t' '\n' | while read -r alarm; do
        echo -e "    ${RED}! $alarm${NC}"
    done
    OVERALL_HEALTHY=false
fi

# 6. Recent Task Failures
echo -e "\n${YELLOW}[6/6] Recent Task Failures (last hour)${NC}"
STOPPED_TASKS=$(aws ecs list-tasks \
    --cluster "$CLUSTER" \
    --service-name "$SERVICE" \
    --desired-status STOPPED \
    --query 'taskArns' \
    --output text 2>/dev/null)

if [[ -n "$STOPPED_TASKS" && "$STOPPED_TASKS" != "None" ]]; then
    STOPPED_COUNT=$(echo "$STOPPED_TASKS" | wc -w)
    echo -e "  ${YELLOW}WARN${NC} - $STOPPED_COUNT recently stopped task(s)"
else
    echo -e "  ${GREEN}PASS${NC} - No recently stopped tasks"
fi

# Summary
echo ""
echo -e "${CYAN}=============================================${NC}"
if [[ "$OVERALL_HEALTHY" == "true" ]]; then
    echo -e "  Overall Status: ${GREEN}HEALTHY${NC}"
else
    echo -e "  Overall Status: ${RED}UNHEALTHY${NC}"
fi
echo -e "${CYAN}=============================================${NC}"
echo ""

# Exit with appropriate code
[[ "$OVERALL_HEALTHY" == "true" ]] && exit 0 || exit 1
