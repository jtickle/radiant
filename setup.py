#!/usr/bin/env python
# Radiant... it's like Luminis but spelled right!

from setuptools import setup, find_packages

with open("README.md", "r") as fh:
    long_description = fh.read()

try:
    with open("requirements.txt", "r") as fh:
        install_requires = [line.strip() for line in fh.readlines()]
except:
    install_requires = []

setup(
    name="radiant",
    version="0.4.13",
    author="Jeff Tickle",
    author_email="jeff@jefftickle.com"
    description="Radiant - like Luminis but spelled right",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/jtickle/radiant",
    packages=find_packages(),
    install_requires=install_requires,
    classifiers=[
        "Development Status :: 2 - Pre-Alpha",
        "Environment :: Console",
        "Intended Audience :: System Administrators",
        "License :: Other/Proprietary License",
        "Natural Language :: English",
    ],
    entry_points={
        'console_scripts': [
            'radiant-gateway = radiant.gateway:main',
            'radiant-httpadapter = radiant.httpadapter:main',
            'radiant-monitor = radiant.monitor:main',
            'radiant-shelladapter = radiant.shelladapter:main',
            'radiant-speedadapter = radiant.speedadapter:main',
        ],
    },
)
