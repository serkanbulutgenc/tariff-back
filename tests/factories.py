from django.contrib.auth import get_user_model
from factory import Faker
from factory import Sequence
from factory import Trait
from factory.django import DjangoModelFactory
from factory.django import Password


class UserFactory(DjangoModelFactory):
    username = Sequence(lambda n: f"user{n}")
    email = Faker("email")
    password = Password("password")

    class Meta:
        model = get_user_model()

    class Params:
        staff = Trait(is_staff=True)
