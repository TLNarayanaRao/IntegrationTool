"""Inspect and recover MINA-owned worker processes on a single host."""

import time

import psutil


def owned_worker(instance):
    pid = instance.get("pid")
    if not isinstance(pid, int) or pid <= 1:
        return None
    try:
        process = psutil.Process(pid)
        started = instance.get("processCreatedAt")
        if started is not None:
            if process.create_time() != started:
                return None
        else:
            # Adopt older workers only when both managed launch IDs match.
            environment = process.environ()
            if not instance.get("deploymentId") or (
                environment.get("MINA_DEPLOYMENT_ID") != instance["deploymentId"]
                or environment.get("MINA_INSTANCE_ID") != instance.get("id")
            ):
                return None
        return process if process.is_running() and process.status() != psutil.STATUS_ZOMBIE else None
    except (psutil.Error, OSError):
        return None


def process_usage(process, *, threads=False, thread_limit=128, include_children=False):
    try:
        children = process.children(recursive=True)[:64] if include_children else []
        age = max(0.001, time.time() - process.create_time())
    except (psutil.Error, OSError):
        return {}
    output = {"rssBytes": 0, "threadCount": 0}
    details = []
    cpu_seconds = 0.0
    for worker in [process, *children]:
        try:
            with worker.oneshot():
                cpu = worker.cpu_times()
                rss, count = worker.memory_info().rss, worker.num_threads()
            cpu_seconds += cpu.user + cpu.system
            output["rssBytes"] += rss
            output["threadCount"] += count
            if threads and len(details) < thread_limit:
                details.extend({"pid": worker.pid, "id": thread.id, "cpuSeconds": round(thread.user_time + thread.system_time, 3)}
                               for thread in worker.threads()[:thread_limit-len(details)])
        except (psutil.Error, OSError):
            if worker is process and not output["threadCount"]:
                return {}
    output["averageCpuPercent"] = round(cpu_seconds * 100 / age, 2)
    if threads:
        output["threads"] = details
    if children:
        output["childPids"] = [child.pid for child in children]
    return output


def stop_recovered_worker(process, force):
    try:
        workers = [process, *reversed(process.children(recursive=True))]
        for worker in workers:
            try:
                worker.kill() if force else worker.terminate()
            except psutil.NoSuchProcess:
                pass
        _, remaining = psutil.wait_procs(workers, timeout=4)
        for worker in remaining:
            try:
                if worker.status() != psutil.STATUS_ZOMBIE:
                    worker.kill()
            except psutil.NoSuchProcess:
                continue
        _, remaining = psutil.wait_procs(remaining, timeout=4)
        if any(worker.is_running() and worker.status() != psutil.STATUS_ZOMBIE for worker in remaining):
            raise TimeoutError("The managed worker did not exit")
    except psutil.NoSuchProcess:
        pass
