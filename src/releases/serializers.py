from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from accounts.models import CustomUser
from goals.models import Goal
from organizations.models import Product, Repository
from releases.models import Release
from releases.service import get_next_release_start_at, validate_release_end_at


def _to_local_date(value):
    if timezone.is_aware(value):
        return timezone.localdate(value)
    return value.date()


class ReleaseSerializer(serializers.ModelSerializer):
    repositories_ids = serializers.PrimaryKeyRelatedField(
        source="repositories",
        queryset=Repository.objects.all(),
        many=True,
        required=True,
    )

    class Meta:
        model = Release
        fields = (
            "id",
            "release_name",
            "start_at",
            "end_at",
            "created_by",
            "product",
            "goal",
            "description",
            "repositories_ids",
        )
        read_only_fields = ("created_by", "product")
        extra_kwargs = {
            "start_at": {"required": False},
        }

    def verify_fields_releases(self, releases, date_start, date_end, release_name):
        if date_start > date_end:
            raise serializers.ValidationError({"message": "The start date must be less than the end date"})

        for release in releases:
            if date_start >= release.start_at and date_start <= release.end_at:
                raise serializers.ValidationError(
                    {"message": "The start date must be greater than the start date of the previous release"}
                )

            if release_name == release.release_name:
                raise serializers.ValidationError({"message": "The release name must be unique"})

    @transaction.atomic
    def create(self, validated_data):
        view = self.context["view"]
        if hasattr(view, "get_product"):
            product = view.get_product()
        else:
            product = Product.objects.get(id=view.kwargs["product_pk"])

        Product.objects.select_for_update().get(pk=product.pk)
        expected_start = get_next_release_start_at(product)
        provided_start = validated_data.get("start_at")

        if expected_start is None:
            if provided_start is None:
                raise serializers.ValidationError({"start_at": ["This field is required."]})
        elif provided_start is None:
            validated_data["start_at"] = expected_start

        release = Release.objects.all().filter(product=product)
        self.verify_fields_releases(
            release,
            validated_data["start_at"],
            validated_data["end_at"],
            validated_data["release_name"],
        )

        if expected_start is not None and _to_local_date(validated_data["start_at"]) != _to_local_date(expected_start):
            raise serializers.ValidationError(
                {"message": "The start date must be the day after the previous release end date"}
            )

        validated_data["created_by"] = CustomUser.objects.get(id=view.request.user.id)
        validated_data["product"] = product
        repositories = validated_data.pop("repositories", [])
        release_instance = Release.objects.create(**validated_data)
        if repositories:
            release_instance.repositories.set(repositories)
        return release_instance

    @transaction.atomic
    def update(self, instance, validated_data):
        Product.objects.select_for_update().get(pk=instance.product_id)
        instance.refresh_from_db()
        start_at = validated_data.get("start_at", instance.start_at)
        if _to_local_date(start_at) != _to_local_date(instance.start_at):
            raise serializers.ValidationError({"start_at": ["The release start date cannot be changed."]})
        if "end_at" in validated_data:
            validated_data["end_at"] = validate_release_end_at(instance, validated_data["end_at"])
        if "release_name" in validated_data:
            duplicates = Release.objects.filter(
                product_id=instance.product_id, release_name=validated_data["release_name"]
            ).exclude(pk=instance.pk)
            if duplicates.exists():
                raise serializers.ValidationError({"message": "The release name must be unique"})
        return super().update(instance, validated_data)


class CheckReleaseSerializer(serializers.Serializer):
    nome = serializers.CharField(max_length=255)
    dt_inicial = serializers.DateField()
    dt_final = serializers.DateField()

    def validate(self, data):
        if data["dt_inicial"] > data["dt_final"]:
            raise serializers.ValidationError({"message": "The start date must be less than the end date"})

        return data


class ReleaseAllSerializer(serializers.ModelSerializer):
    class Meta:
        model = Release
        fields = "__all__"


class ReleaseAccomplishedSerializer(serializers.ModelSerializer):
    class Meta:
        model = Goal
        fields = "data"
