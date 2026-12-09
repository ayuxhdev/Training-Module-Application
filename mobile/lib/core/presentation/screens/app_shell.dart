import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/core/presentation/components/error_view.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';

class AppShell extends ConsumerWidget {
  final Widget child;
  final String location;

  const AppShell({super.key, required this.child, required this.location});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final authState = ref.watch(authControllerProvider);

    if (authState is AuthInitial || authState is AuthLoading) {
      return const Scaffold(
        body: LoadingView(
          message: 'Checking your account',
          branding: GardensNeedLogo(width: 144, height: 72),
        ),
      );
    }

    if (authState is AuthError) {
      return Scaffold(
        body: ErrorView(
          title: 'Authentication unavailable',
          message: authState.error.message,
          onRetry: () =>
              ref.read(authControllerProvider.notifier).retryAuthentication(),
        ),
      );
    }

    if (authState is AuthUnauthenticated &&
        ref
            .read(authControllerProvider.notifier)
            .canRecoverLessonDraft(location)) {
      // Keep the owned local draft mounted, without authenticated navigation.
      return Scaffold(body: child);
    }

    if (authState is! AuthAuthenticated) return const SizedBox.shrink();
    final identity = authState.identity;
    final canAccessWorkspace =
        identity.canManage ||
        identity.canViewTeam ||
        identity.canManageTraining;
    final paths = [
      if (identity.canLearn) '/dashboard',
      if (identity.canLearn) '/learning',
      if (canAccessWorkspace) '/workspace',
      '/profile',
    ];
    final destinations = [
      if (identity.canLearn)
        NavigationDestination(
          icon: const Icon(Icons.dashboard_outlined),
          selectedIcon: const Icon(Icons.dashboard_rounded),
          label: context.tr('Dashboard'),
        ),
      if (identity.canLearn)
        NavigationDestination(
          icon: const Icon(Icons.school_outlined),
          selectedIcon: const Icon(Icons.school_rounded),
          label: context.tr('Learning'),
        ),
      if (canAccessWorkspace)
        NavigationDestination(
          icon: const Icon(Icons.workspaces_outline),
          selectedIcon: const Icon(Icons.workspaces),
          label: identity.canManage || identity.canManageTraining
              ? context.tr('Management')
              : context.tr('Team'),
        ),
      NavigationDestination(
        icon: const Icon(Icons.person_outline_rounded),
        selectedIcon: const Icon(Icons.person_rounded),
        label: context.tr('Profile'),
      ),
    ];
    final matched = paths.indexWhere(
      (path) => location == path || location.startsWith('$path/'),
    );
    final currentIndex = matched < 0
        ? location.startsWith('/workspace/')
              ? paths.indexOf('/profile')
              : 0
        : matched;

    final scheme = Theme.of(context).colorScheme;
    final size = MediaQuery.sizeOf(context);
    final useRail =
        destinations.length > 1 && size.width >= 900 && size.height >= 480;
    final largeText = MediaQuery.textScalerOf(context).scale(12) > 16;
    void navigate(int index) => context.go(paths[index]);

    return Scaffold(
      body: useRail
          ? Row(
              children: [
                SafeArea(
                  right: false,
                  child: NavigationRail(
                    selectedIndex: currentIndex,
                    onDestinationSelected: navigate,
                    labelType: largeText
                        ? NavigationRailLabelType.selected
                        : NavigationRailLabelType.all,
                    destinations: [
                      for (final destination in destinations)
                        NavigationRailDestination(
                          icon: destination.icon,
                          selectedIcon: destination.selectedIcon,
                          label: Text(destination.label),
                        ),
                    ],
                  ),
                ),
                VerticalDivider(width: 1, color: scheme.outlineVariant),
                Expanded(child: child),
              ],
            )
          : child,
      bottomNavigationBar: destinations.length < 2 || useRail
          ? null
          : DecoratedBox(
              decoration: BoxDecoration(
                border: Border(top: BorderSide(color: scheme.outlineVariant)),
              ),
              child: NavigationBar(
                backgroundColor: scheme.surfaceContainerLow,
                elevation: 0,
                labelBehavior: largeText
                    ? NavigationDestinationLabelBehavior.onlyShowSelected
                    : NavigationDestinationLabelBehavior.alwaysShow,
                selectedIndex: currentIndex,
                onDestinationSelected: navigate,
                destinations: destinations,
              ),
            ),
    );
  }
}
