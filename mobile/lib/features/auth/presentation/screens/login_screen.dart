import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_settings.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';

class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen> {
  final _employeeCodeController = TextEditingController();
  final _passwordController = TextEditingController();
  final _formKey = GlobalKey<FormState>();
  bool _isPasswordVisible = false;

  @override
  void dispose() {
    _employeeCodeController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  void _onLoginPressed() {
    if (_formKey.currentState!.validate()) {
      ref
          .read(authControllerProvider.notifier)
          .login(_employeeCodeController.text.trim(), _passwordController.text);
    }
  }

  @override
  Widget build(BuildContext context) {
    final authState = ref.watch(authControllerProvider);

    ref.listen<AuthState>(authControllerProvider, (previous, next) {
      if (next is AuthError) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(next.error.message)));
      }
    });

    final isLoading = authState is AuthLoading || authState is AuthInitial;
    final passwordVisibilityTooltip = _isPasswordVisible
        ? context.tr('Hide password')
        : context.tr('Show password');

    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Login'),
        actions: const [GardensNeedHeaderMark()],
      ),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 560),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  CinematicHero(
                    eyebrow: "Garden's Need",
                    title: context.tr('Welcome to your workspace.'),
                    subtitle: context.tr(
                      'Sign in with your Garden’s Need account.',
                    ),
                    icon: Icons.school_outlined,
                  ),
                  const SizedBox(height: 20),
                  const LanguageSettings(compact: true),
                  const SizedBox(height: 16),
                  CustomCard(
                    child: Form(
                      key: _formKey,
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          TextFormField(
                            controller: _employeeCodeController,
                            decoration: InputDecoration(
                              labelText: context.tr('Username'),
                            ),
                            enabled: !isLoading,
                            validator: (value) {
                              if (value == null || value.trim().isEmpty) {
                                return context.tr('Please enter your username');
                              }
                              return null;
                            },
                          ),
                          const SizedBox(height: 16),
                          TextFormField(
                            controller: _passwordController,
                            decoration: InputDecoration(
                              labelText: context.tr('Password'),
                              suffixIcon: Semantics(
                                label: passwordVisibilityTooltip,
                                button: true,
                                child: IconButton(
                                  tooltip: passwordVisibilityTooltip,
                                  onPressed: () {
                                    setState(() {
                                      _isPasswordVisible = !_isPasswordVisible;
                                    });
                                  },
                                  icon: Icon(
                                    _isPasswordVisible
                                        ? Icons.visibility_off_outlined
                                        : Icons.visibility_outlined,
                                  ),
                                ),
                              ),
                            ),
                            obscureText: !_isPasswordVisible,
                            enabled: !isLoading,
                            validator: (value) {
                              if (value == null || value.isEmpty) {
                                return context.tr('Please enter your password');
                              }
                              return null;
                            },
                          ),
                          const SizedBox(height: 32),
                          if (isLoading)
                            const Center(child: CircularProgressIndicator())
                          else
                            ElevatedButton(
                              onPressed: _onLoginPressed,
                              child: const LocalizedText('Login'),
                            ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
