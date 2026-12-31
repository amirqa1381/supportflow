from django.contrib.auth.tokens import PasswordResetTokenGenerator


class AccountActivationTokenGenerator(PasswordResetTokenGenerator):
    """Activation token bound to the user's state, so it's single-use."""

    def _make_hash_value(self, user, timestamp):
        # Keep the parent's hash (pk, password hash, last_login, email)
        # and add is_active, so the token dies once the account is active.
        return f"{super()._make_hash_value(user, timestamp)}{user.is_active}"


class PasswordResetToken(PasswordResetTokenGenerator):
    """Token for password reset links only."""

    # Its own salt, so reset and activation tokens are not interchangeable.
    key_salt = "apps.accounts.tokens.PasswordResetToken"

    def _make_hash_value(self, user, timestamp):
        return f"{super()._make_hash_value(user, timestamp)}{user.is_active}"


password_reset_token = PasswordResetToken()
account_activation_token = AccountActivationTokenGenerator()