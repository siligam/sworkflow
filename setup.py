# -*- coding: utf-8 -*-

from setuptools import setup
import pathlib


here = pathlib.Path(__file__).parent.resolve()
long_description = (here / "README.md").read_text(encoding="utf-8")

setup(
    name="sworkflow-hpc",
    version="0.3.2",
    description="Define Slurm job workflows in YAML or Python: check, submit, resume and cancel them with one command",
    long_description=long_description,
    long_description_content_type="text/markdown",
    python_requires=">=3.10",
    package_dir={"": "."},
    packages=[
        "sworkflow",
    ],
    install_requires=["pyyaml", "graphviz", "click"],
    extras_require={
        "dev": ["pytest"],
        "docs": ["mkdocs", "mkdocs-material", "mkdocstrings[python]"],
    },
    entry_points="""
        [console_scripts]
        sworkflow=sworkflow:cli
    """,
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: Developers",
        "Intended Audience :: Information Technology",
        "Intended Audience :: Science/Research",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Programming Language :: Python :: 3.14",
        "Programming Language :: Python :: 3.15",
    ],
    author="Pavan Siligam",
    author_email="18737242+siligam@users.noreply.github.com",
    license="MIT",
    url="https://github.com/siligam/sworkflow",
    project_urls={
        "Documentation": "https://siligam.github.io/sworkflow/",
        "Changelog": "https://siligam.github.io/sworkflow/changelog/",
    },
    keywords="slurm hpc workflow dependency sbatch",
)
