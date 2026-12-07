from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from accounts.models import CustomUser
from goals.models import Goal
from organizations.models import Product, Repository
from releases.models import Release
from releases.service import (
    get_next_release_start_at,
    is_release_active,
    is_release_deletable,
    validate_release_end_at,
)


def _to_local_date(value):
    if timezone.is_aware(value):
        return timezone.localdate(value)
    return value.date()


class ReleaseSerializer(serializers.ModelSerializer):
    is_active = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    def get_is_active(self, obj) -> bool:
        return is_release_active(obj)

    def get_can_delete(self, obj) -> bool:
        return is_release_deletable(obj)

    repositories_ids = serializers.PrimaryKeyRelatedField(
        source="repositories",
        queryset=Repository.objects.all(),
        many=True,
        required=True,
    )
    close_active_release = serializers.BooleanField(required=False, default=False, write_only=True)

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
            "close_active_release",
            "is_active",
            "can_delete",
        )
        read_only_fields = ("created_by", "product")
        extra_kwargs = {
            "start_at": {"required": False},
        }

    def verify_fields_releases(self, releases, date_start, date_end, release_name):
        start_date = _to_local_date(date_start)
        end_date = _to_local_date(date_end)

        if start_date > end_date:
            raise serializers.ValidationError({"message": "The start date must be less than the end date"})

        for release in releases:
            rel_start = _to_local_date(release.start_at)
            rel_end = _to_local_date(release.end_at)
            if rel_start <= start_date <= rel_end:
                raise serializers.ValidationError(
                    {"message": "The start date must be greater than the start date of the previous release"}
                )
            if start_date <= rel_end and end_date >= rel_start:
                raise serializers.ValidationError({"message": "Release dates overlap with an existing release"})

            if release_name == release.release_name:
                raise serializers.ValidationError({"message": "The release name must be unique"})

    def _close_active_release_for_today(self, product):
        today = timezone.localdate()
        tz = timezone.get_current_timezone()
        latest_release = Release.objects.select_for_update().filter(product=product).order_by("-end_at", "-id").first()
        if latest_release is None:
            return None

        latest_start = _to_local_date(latest_release.start_at)
        latest_end = _to_local_date(latest_release.end_at)

        if latest_start > today:
            raise serializers.ValidationError({"message": "Não é possível encerrar uma release futura."})

        if latest_start <= today <= latest_end:
            if latest_start >= today:
                raise serializers.ValidationError(
                    {"message": "Não é possível encerrar uma release iniciada hoje para criar uma nova release."}
                )

            yesterday = today - timedelta(days=1)
            latest_release.end_at = timezone.make_aware(datetime.combine(yesterday, datetime.min.time()), tz)
            latest_release.save(update_fields=["end_at"])
            return timezone.make_aware(datetime.combine(today, datetime.min.time()), tz)

        return None

    @transaction.atomic
    def create(self, validated_data):
        view = self.context["view"]
        if hasattr(view, "get_product"):
            product = view.get_product()
        else:
            product = Product.objects.get(id=view.kwargs["product_pk"])

        Product.objects.select_for_update().get(pk=product.pk)
        close_active_release = validated_data.pop("close_active_release", False)
        if close_active_release:
            today_start = self._close_active_release_for_today(product)
            if today_start is not None and validated_data.get("start_at") is None:
                validated_data["start_at"] = today_start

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
