"""Golden projects of the cloud platforms, against the recorded answers of their adapter tests."""
from __future__ import annotations

import pytest
import test_adapter_cloudml as cloud
from golden_case import the_golden_project

bucket, serve = cloud.bucket, cloud.serve


class Platform:
    test_the_golden_project = the_golden_project

    def source(self):
        source = self.make_source(None)
        source.inspect(self.location(), cloud.Scope())
        return source


class TestVertex(Platform):
    @pytest.fixture(autouse=True)
    def _sample(self, serve):
        self.server = serve(cloud.vertex_answers)

    def make_source(self, context):
        return cloud.vertex(self.server)

    def location(self):
        return "vertex://my-project/europe-west4"


class TestDatabricks(Platform):
    @pytest.fixture(autouse=True)
    def _sample(self, serve):
        self.server = serve(cloud.databricks_answers(False))

    def make_source(self, context):
        return cloud.databricks(self.server)[0]

    def location(self):
        return cloud.databricks(self.server)[1]


class TestAzureml(Platform):
    @pytest.fixture(autouse=True)
    def _sample(self, serve):
        self.server = serve(cloud.azure_answers)

    def make_source(self, context):
        return cloud.azure(self.server)

    def location(self):
        return cloud.AZURE
