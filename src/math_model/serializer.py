from rest_framework import serializers

from characteristics.serializers import CalculatedCharacteristicSerializer
from measures.serializers import CalculatedMeasureSerializer
from metrics.serializers import CollectedMetricSerializer
from subcharacteristics.serializers import CalculatedSubCharacteristicSerializer
from tsqmi.serializers import TSQMISerializer


class GithubJSONSerializer(serializers.Serializer):
    metrics = serializers.DictField()


class SonarQubeJSONSerializer(serializers.Serializer):
    """
    Serializer for SonarQube JSON data.
    """

    paging = serializers.DictField()
    baseComponent = serializers.DictField()
    components = serializers.ListField()


class MetricsSerializer(serializers.Serializer):
    sonarqube = SonarQubeJSONSerializer(required=False)
    github = serializers.DictField(required=False)
    gitlab = serializers.DictField(required=False)


class CalculatedCharacteristicResultSerializer(CalculatedCharacteristicSerializer):
    """Inclui a chave textual da característica na resposta do cálculo."""

    key = serializers.CharField(source="characteristic.key", read_only=True)

    class Meta(CalculatedCharacteristicSerializer.Meta):
        fields = (*CalculatedCharacteristicSerializer.Meta.fields, "key")


class CalculateResponseSerializer(serializers.Serializer):
    metrics = CollectedMetricSerializer(many=True)
    measures = CalculatedMeasureSerializer(many=True)
    subcharacteristics = CalculatedSubCharacteristicSerializer(many=True)
    characteristics = CalculatedCharacteristicResultSerializer(many=True)
    tsqmi = TSQMISerializer()
