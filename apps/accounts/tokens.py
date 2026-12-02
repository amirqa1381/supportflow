from django.contrib.auth.tokens import PasswordResetTokenGenerator


class AccountActivationTokenGenerator(PasswordResetTokenGenerator):
    """Activation token bound to the user's state, so it's single-use."""

    def _make_hash_value(self, user, timestamp):
        # Keep the parent's hash (pk, password hash, last_login, email)
        # and add is_active, so the token dies once the account is active.
        return f"{super()._make_hash_value(user, timestamp)}{user.is_active}"


account_activation_token = AccountActivationTokenGenerator()