# Executable activity loops (formerly groups)

Studio calls every type below a *loop*, including Scope, If and JDBC Transaction. Saved projects, `groups` in Task JSON, `groupMaxIterations` and error codes such as `GROUP_VALIDATION` keep their original names, so existing projects and exports still work.

MINA loops are persisted execution boundaries, not drawing-only containers. A loop owns a connected set of activities and can be nested through `parent_group_id`. Activities have one direct loop owner; a parent loop includes the activities of its child loops at runtime.

## Supported runtime semantics

| Loop type in Studio | Runtime behavior |
|---|---|
| Scope / None | Runs the enclosed single-entry, single-exit graph once. |
| If | Evaluates `condition` before entry and skips the complete loop when false. |
| While | Evaluates `condition` before the first and every following iteration. `maxIterations` prevents runaway execution. |
| Iterate / For Each | Resolves `source` or `collection`, exposes `itemVariable` and `indexVariable`, and runs once per item. A single object (not a list) runs one iteration with that object as the item. |
| Repeat Until True | Runs once, evaluates `condition` at the end, and repeats until true. Legacy count-based definitions remain readable. |
| Repeat on Error Until True | Retries the complete loop after an unhandled member fault while `stopCondition` is false. A true condition propagates the current fault without another attempt. Every attempt starts from the same input the first attempt received. |
| Critical Section | Acquires a runtime-wide named lock before entry and releases it on success, fault, or debugger stop. Concurrent jobs using the same lock wait. A nested loop or sub task of the same job that asks for a lock the job already holds enters without waiting. Parallel branches of that job still enter one after the other. |
| JDBC Transaction | Opens one connection for the loop, supplies it to every matching JDBC activity, including those in parallel branches of a called Sub Task, commits only after successful exit, and rolls back on an escaping fault or stopped debugger. |
| Pick First | When several transitions match at the same point, follows only the first one instead of all of them. Nothing runs at the same time. |
| Parallel For Each | Runs the body once per item concurrently, up to the configured parallelism, and collects results in item order. |
| Scatter-Gather | Sends the same input to several routes at the same time, waits for all of them and collects their results. |
| First Successful | Tries the routes one after another and stops at the first one that succeeds. |
| Background Scope (`async`) | Starts the body in the background and continues the task without waiting. |

Loop exceptions first follow an explicit member error transition. Otherwise Repeat on Error gets the nearest retry opportunity. An exhausted/unhandled error unwinds loop resources and propagates to the Task Catch handler or caller.

A loop can also fail as a whole: its list is not a list, or a route of a parallel loop failed. That error is reported at the first activity of the loop, and an Error transition handles it only when it leaves the loop. An Error transition to a step inside the same loop handles that activity only, because the loop is not running. Without one, the Task Catch handler or the caller receives the error.

A loop of quick activities shares the process with other work. Between two iterations it lets other jobs, HTTP requests, Stop, timeouts and the Control Plane heartbeat have their turn, in Run, Debug, exported applications and deployments.

## Editing and nesting

There are three ways to make a loop: select connected activities and choose **Loops**, drop a loop from the palette on an activity, or right-click an activity and choose **Add to Loop…**.

The loop frame is drawn behind its activities. Its title shows the name, the type and what it repeats, for example `each order in ${Parse-Orders.orders}`. A **!** in the title means that the loop cannot run yet; hover over it for the reason, or click it to open the editor.

- Double-click the title, or use its button, to edit the name, type, membership, parent, condition or collection, retry settings, or JDBC resource. Right-click it for **Edit Loop**, **Select Its Activities** and **Delete Loop**. Drag it to move the loop with its activities.
- Drag an activity into the frame to add it to the loop. **Start**, **End**, **Catch**, event activities and **HTTP Send Response** do not join.
- Right-click an activity and choose **Take Out of** the loop to run it outside. In a nested loop it moves to the loop around it. Check its arrows afterwards.
- **+** on the last activity of a loop adds the next step inside the loop. **+** on the activity before a loop adds a step outside it.

A loop around other loops is drawn larger, so every title stays readable. Loop definitions, membership, nesting, and configuration are saved in Task JSON and included in project/deployment archives.

Deleting or cutting an activity removes it from its loop. Deleting a loop keeps its activities and moves its child loops to its parent. Copying activities also copies every loop whose members are all in the selection; the pasted loops are named `<name>-Copy` and keep their nesting.

## Data-driven loop configuration

The loop editor uses the same Data, Functions, Constants, and project-property browser as an activity Input tab. Conditions and collections can be dragged from initial Task input, any earlier activity output, a prior-iteration output from inside the loop, environment properties, typed constants, built-in functions, or project functions.

- **If** evaluates its mapped boolean before entering the loop.
- **While True** evaluates before the first iteration and again after each completed iteration.
- **Iterate / For Each** resolves the mapped collection once at loop entry and runs exactly `count(collection)` times. For Each can alternatively use an inclusive start/end/increment counter range. The named current element and one-based index are published through the configured variables and through the stable `currentElement` / `currentIndex` aliases. Enclosed activities see these values in their Input Data browser. Optional accumulated output collects the loop-exit result from every successful iteration into the named Task Variable, which keeps the list after the loop ends. When that variable is declared, its type must be array or any.
- **Repeat Until True** always runs once and evaluates the mapped boolean after the loop body.
- **Repeat on Error Until True** publishes the current fault as `${context.error}` and `${vars.error}` before evaluating the stop condition. False clears failed-attempt activity output and restarts the entire loop; true stops retrying and propagates the fault. Retry count and interval accept expressions and default to `${properties.advanced.retryCount}` and `${properties.advanced.retryIntervalSeconds}`. A blank retry count uses the `advanced.retryCount` property (3 when the property is missing). When a retry succeeds, `vars.error` and `context.error` no longer hold the retried fault. If the stop condition itself fails, a warning is logged, retrying stops and the original fault propagates.
- **Critical Section** acquires its named lock before the first enclosed activity and retains ownership until that loop execution completes, fails, or is stopped. Other jobs using the same named lock wait. The lock is re-entrant within one job, so nesting two sections with the same lock, or calling a sub task that uses it, does not deadlock. Parallel branches of that job still enter one after the other. A spawned sub task is a separate job and waits.

`maxIterations` and `retryCount` are safety boundaries, not substitutes for data conditions. New loops default `maxIterations` to `${properties.advanced.groupMaxIterations}`, so each environment can tune the protection without modifying the Task. A blank or `0` limit uses that property (10,000 when it is missing); a negative limit fails validation. Iterate and For Each check the collection size before the first iteration and fail with `GROUP_ITERATION_LIMIT` instead of processing part of it.

## How a loop exits

A loop normally has one exit activity. Two other ways out are allowed and do not count as extra exits:

- **Error transitions** that leave the loop are exception paths. Their sources are not exits.
- **Conditional transitions** (Success with condition, or No match) that leave the loop from an activity that also branches inside it are *breaks*: the loop ends early along that path.

When no plain success transition leaves the loop, the exit is the member that has a transition leaving the loop.

## Validation rules

- A loop must resolve to exactly one graph entry and one graph exit.
- Direct membership is exclusive. Nest loops with `parent_group_id` instead of assigning an activity twice.
- Loops with no activities and no child loops, missing members/parents, parent cycles, and missing loop configuration fail validation.
- Starter/event, End, and Catch activities cannot be direct loop members.
- Parallel For Each, Scatter-Gather, First Successful and Background Scope cannot run inside a JDBC Transaction or Critical Section, and cannot contain **HTTP Send Response**. Studio reports this before a run.
- A Parallel For Each may be the last step of another one. So may a Scope whose fault handler continues.
- A JDBC transaction loop uses one JDBC resource. Python-native adapters retain one DB-API connection. SQL Server and Oracle Java-driver configurations retain one dedicated bridge worker and one physical JDBC connection for the complete loop.
- Parallel success fan-out inside a loop is rejected until deterministic join/cancellation semantics are qualified.

## Debugging

Step In, Step Over, Continue, and Stop use the same loop boundary scheduler as Run. Debug responses include `currentGroupIds`, per-loop `groupIterations`, and loop IDs in each call-stack frame. Stopping or failing a debug session rolls back active JDBC transactions. Parallel For Each, Scatter-Gather, First Successful and Background Scope loops run as one debugger step; a breakpoint inside one of them does not pause, and the debugger logs a warning when the session starts.

## Deployment schema

Project and deployment manifests now use format version 2 and advertise `features.groups = runtime-v1`. Each packaged Task JSON carries its `groups` array with membership, nesting, layout, and runtime configuration.
