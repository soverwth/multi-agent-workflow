import type { Task } from '../types/task';

export const taskContentLabels = {
  goal: '目标',
  inputs: '输入',
  planned_outputs: '预期输出',
  acceptance: '验收条件',
  required_test_ids: '测试编号',
  priority: '优先级',
} as const;

export type TaskContent = Pick<Task, keyof typeof taskContentLabels>;
export const taskContentKeys = Object.keys(taskContentLabels) as (keyof TaskContent)[];

export function taskFieldMatches(left: TaskContent, right: TaskContent, key: keyof TaskContent) {
  return JSON.stringify(left[key]) === JSON.stringify(right[key]);
}

export function taskDraftShape(task: Task) {
  return JSON.stringify([task.depends_on, ...taskContentKeys.map((key) => task[key])]);
}
