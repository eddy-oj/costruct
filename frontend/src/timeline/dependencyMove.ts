import type { TimelineDependency, TimelineTask } from '../types'
import { addDays } from './geometry'
import { timelineDescendants } from './hierarchyDrag'

const predecessorAnchor = (item: TimelineTask, dependency: TimelineDependency) => dependency.dependency_type.startsWith('start') ? item.start_date : item.finish_date
const successorAnchor = (item: TimelineTask, dependency: TimelineDependency) => dependency.dependency_type.endsWith('start') ? item.start_date : item.finish_date

export interface DependencyMovePlan {
  movedBranchIds: Set<string>
  dependentIds: Set<string>
  violatedDependencies: TimelineDependency[]
}

/**
 * Plans the dependency portion of a whole-activity move. Hierarchy descendants
 * travel with their parent, while dependency successors (and their hierarchy
 * branches) are offered as the optional follow-on move.
 */
export function planDependencyMove(
  rootId: string,
  dayDelta: number,
  schedules: TimelineTask[],
  dependencies: TimelineDependency[],
): DependencyMovePlan {
  const byId = new Map(schedules.map((item) => [item.id, item]))
  const movedBranchIds = new Set([rootId, ...timelineDescendants(rootId, schedules).map((item) => item.id)])
  const relevantDependencies = dependencies.filter((dependency) => byId.has(dependency.predecessor_id) && byId.has(dependency.successor_id))
  const violatedDependencies = relevantDependencies.filter((dependency) => {
    if (!movedBranchIds.has(dependency.predecessor_id) || movedBranchIds.has(dependency.successor_id)) return false
    const predecessor = byId.get(dependency.predecessor_id)!
    const successor = byId.get(dependency.successor_id)!
    const requiredSuccessorDate = addDays(predecessorAnchor(predecessor, dependency), dayDelta + dependency.lag_days)
    return successorAnchor(successor, dependency) < requiredSuccessorDate
  })

  const dependencyIds = new Set<string>()
  const queue = [...movedBranchIds]
  while (queue.length) {
    const predecessorId = queue.shift()!
    for (const dependency of relevantDependencies) {
      if (dependency.predecessor_id !== predecessorId || movedBranchIds.has(dependency.successor_id) || dependencyIds.has(dependency.successor_id)) continue
      dependencyIds.add(dependency.successor_id)
      queue.push(dependency.successor_id)
    }
  }

  const dependentIds = new Set(dependencyIds)
  for (const id of dependencyIds) {
    for (const descendant of timelineDescendants(id, schedules)) {
      if (!movedBranchIds.has(descendant.id)) dependentIds.add(descendant.id)
    }
  }
  return { movedBranchIds, dependentIds, violatedDependencies }
}
