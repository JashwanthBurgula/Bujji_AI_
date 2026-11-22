from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from loguru import logger
from core.intent_parser import Intent

class Step(BaseModel):
    tool: str
    action: str  
    params: Dict
    description: str

class ExecutionPlan(BaseModel):
    goal: str
    steps: List[Step]
    estimated_time: float

class PlanResult(BaseModel):
    success: bool
    output: str
    steps_completed: int
    error: Optional[str] = None

class Planner:
    def __init__(self):
        self.tools: Dict[str, Any] = {}

    def register_tool(self, name: str, tool: Any) -> None:
        self.tools[name] = tool
        logger.info(f"Registered tool: {name}")

    def plan(self, intent: Intent, context: Dict) -> ExecutionPlan:
        logger.info(f"Creating plan for intent: {intent.action}")
        
        # Simple fast path for known actions
        if intent.action == 'open_app':
            return ExecutionPlan(
                goal=f"Open application {intent.entities.get('app', '')}",
                steps=[
                    Step(
                        tool='system_tool',
                        action='execute_command',
                        params={'command': f"start {intent.entities.get('app', '')}"},
                        description=f"Opening {intent.entities.get('app', '')}"
                    )
                ],
                estimated_time=1.0
            )
            
        # Default empty plan
        return ExecutionPlan(
            goal=intent.text,
            steps=[],
            estimated_time=0.0
        )

    def execute(self, plan: ExecutionPlan) -> PlanResult:
        logger.info(f"Executing plan: {plan.goal}")
        steps_completed = 0
        output_log = []
        
        for step in plan.steps:
            logger.info(f"Executing step: {step.description}")
            if step.tool not in self.tools:
                error_msg = f"Tool '{step.tool}' not found"
                logger.error(error_msg)
                return PlanResult(success=False, output="\n".join(output_log), steps_completed=steps_completed, error=error_msg)
                
            try:
                tool_instance = self.tools[step.tool]
                action_method = getattr(tool_instance, step.action, None)
                if not action_method:
                    raise AttributeError(f"Action '{step.action}' not found on tool '{step.tool}'")
                    
                result = action_method(**step.params)
                output_log.append(f"Step '{step.description}' completed: {result}")
                steps_completed += 1
            except Exception as e:
                error_msg = f"Error executing step '{step.description}': {e}"
                logger.error(error_msg)
                return PlanResult(success=False, output="\n".join(output_log), steps_completed=steps_completed, error=error_msg)
                
        return PlanResult(
            success=True, 
            output="\n".join(output_log) if output_log else "Plan executed successfully.",
            steps_completed=steps_completed
        )

    def verify(self, plan: ExecutionPlan, result: PlanResult) -> bool:
        return result.success and result.steps_completed == len(plan.steps)

planner = Planner()
