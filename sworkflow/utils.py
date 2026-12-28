import yaml


def load_yaml(filename):
    """Read a YAML file and return its contents as a Python object.

    Args:
        filename: Path to the YAML file.

    Returns:
        The parsed YAML content (typically a dict).
    """
    with open(filename, "r") as fid:
        d = yaml.safe_load(fid)
    return d


def check_workflow(content):
    """Check the content of a workflow file and return its three sections.

    Args:
        content: What :func:`load_yaml` returned. Missing or empty sections
            count as empty.

    Returns:
        The dicts ``(dependency, jobs, job_ids)``. Job IDs are turned into
        strings, since a hand-written ID is a number in YAML.

    Raises:
        ValueError: If the content doesn't have the expected form.
    """
    content = content or {}
    if not isinstance(content, dict):
        raise ValueError("a workflow file needs the sections 'dependency' and 'jobs'")
    sections = []
    for section in ("dependency", "jobs", "job_ids"):
        entries = content.get(section) or {}
        if not isinstance(entries, dict):
            raise ValueError(f"'{section}' must map job names to values")
        for name, value in entries.items():
            if not isinstance(name, str):
                raise ValueError(
                    f"job name {name!r} in '{section}' is not text; put it in quotes"
                )
            if section != "job_ids" and not (isinstance(value, str) and value.strip()):
                raise ValueError(f"'{name}' in '{section}' must be text, not {value!r}")
        sections.append(dict(entries))
    dependency, jobs, job_ids = sections
    return dependency, jobs, {name: str(i) for name, i in job_ids.items()}


def save_yaml(content, filename):
    """Write a Python object to a YAML file.

    Args:
        content: The object to serialize (typically a dict).
        filename: Destination file path.
    """
    with open(filename, "w") as fid:
        yaml.safe_dump(content, fid, sort_keys=False)
    return


def ascii_graph(workflow, label=str):
    """Render a workflow as indented plain text, one job per line.

    Jobs are listed in submission order and indented by their depth in the
    DAG; each line ends with ``<- predecessors``. Runs locally, so job names
    never leave the machine.

    Args:
        workflow: The :class:`~sworkflow.model.Workflow`.
        label: Function that returns the text to show for a job name.

    Returns:
        The multi-line string.
    """
    level = {}
    lines = []
    for job in workflow:
        before = job.predecessors
        level[job.name] = 1 + max((level[p] for p in before), default=-1)
        text = label(job.name)
        if before:
            text += "  <- " + ", ".join(before)
        lines.append("    " * level[job.name] + text)
    return "\n".join(lines)


def in_jupyter():
    """Return ``True`` if the current process is running inside a Jupyter kernel.

    Distinguishes Jupyter notebooks from terminal IPython sessions by checking
    the IPython shell class name.

    Returns:
        ``True`` when running in a Jupyter notebook or JupyterLab cell,
        ``False`` otherwise (including plain Python, terminal IPython, and
        environments where IPython is not installed).
    """
    try:
        from IPython.core import getipython
    except ImportError:
        return False
    ipy = getipython.get_ipython()
    if ipy is None:
        return False
    if "terminal" in str(ipy):
        return False
    return True
