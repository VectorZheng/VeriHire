"""Generate deterministic learning plan drafts from the gap assessment."""
from typing import Literal

from pydantic import StrictBool

from .deliberation import assert_no_automation_signals
from .skill_gap import GapItem, Skill, Strengthening, StrictModel, Text


class LearningPlanItem(StrictModel):
    skill: Skill
    action: Literal['先不补', '先核实', '要补']
    plan_type: Literal['skill_training', 'evidence_verification', 'no_action_needed']
    duration_weeks: int
    objective: str
    actions: list[str]
    deliverable: str
    verification_method: str
    job_quote: Text
    review_quote: Text | None


class LearningPlanDraft(StrictModel):
    status: Literal['draft_pending_human_review'] = 'draft_pending_human_review'
    requires_human_approval: Literal[True] = True
    requires_employee_feedback: Literal[True] = True
    can_auto_bind_kpi: Literal[False] = False
    adjustment_channel: str = '遇大型项目可向主管申请调整期限。员工可通过主管或人力支持渠道反馈或申诉。'
    boundary_notice: str = '仅用于入职后能力培养，须经人工审核并征求员工反馈。草稿不含绩效或人事结论。'
    items: list[LearningPlanItem]


_TRAINING = {
    'SQL': (2, '独立编写可复现的分析查询', ['练习多表连接和窗口函数', '用样例数据验证空值及重复行'], '查询脚本和预期结果', '提供一条脱敏查询及其预期结果，说明如何验证连接后的行数。'),
    '指标口径': (2, '定义可复算的业务指标', ['明确分子、分母和时间窗口', '用样例数据核对边界记录'], '指标字典和复算表', '提供指标定义和复算样本，说明如何处理去重和时间窗口。'),
    '实验设计': (4, '编写可执行的对照实验方案', ['定义假设、分组与主指标', '估算样本量并列出停止条件'], '实验方案和样本量计算记录', '提供脱敏实验方案，说明分组、样本量和停止条件。'),
    'Python': (3, '交付可重复运行的数据处理脚本', ['清洗样例数据并记录异常行', '为缺失值和重复行编写测试'], '脚本、样例输入和测试结果', '提供脱敏脚本、样例输入输出及异常数据处理说明。'),
}


def _plan_item(gap: GapItem) -> LearningPlanItem:
    weeks, objective, actions, deliverable, evidence_request = _TRAINING[gap.skill]
    if gap.action == '要补':
        return LearningPlanItem(
            **gap.model_dump(), plan_type='skill_training', duration_weeks=weeks,
            objective=objective, actions=actions, deliverable=deliverable,
            verification_method='每周由导师用样例数据核对进度，末周复现产出并记录员工反馈。',
        )
    if gap.action == '先核实':
        return LearningPlanItem(
            **gap.model_dump(), plan_type='evidence_verification', duration_weeks=1,
            objective=f'核实 {gap.skill} 的实际应用经历', actions=[evidence_request],
            deliverable='脱敏证据及本人贡献说明',
            verification_method='一周内由审核人核对材料与岗位要求，并记录员工反馈。',
        )
    return LearningPlanItem(
        **gap.model_dump(), plan_type='no_action_needed', duration_weeks=0,
        objective=f'保留 {gap.skill} 的已有证据', actions=[],
        deliverable='已有证据原句', verification_method='人工审核草稿时核对已有证据。',
    )


def build_learning_plan_draft(
    strengthening: Strengthening, *, interview_passed: StrictBool,
) -> LearningPlanDraft:
    assert_no_automation_signals(strengthening.model_dump())
    if interview_passed is not True:
        raise ValueError('学习计划需要系统外明确确认通过面试')
    seen: set[Skill] = set()
    for gap in strengthening.items:
        if gap.skill in seen:
            raise ValueError('补强单包含重复技能')
        seen.add(gap.skill)
        if gap.skill not in gap.job_quote:
            raise ValueError('岗位原句必须包含对应技能')
        if gap.action == '要补':
            if gap.review_quote is not None:
                raise ValueError('要补条目不得带有审查原句')
        elif not gap.review_quote or gap.skill not in gap.review_quote:
            raise ValueError('审查原句必须包含对应技能')
    result = LearningPlanDraft(items=[_plan_item(gap) for gap in strengthening.items])
    assert_no_automation_signals(result.model_dump())
    return result
