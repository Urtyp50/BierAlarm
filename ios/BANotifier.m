// Local notifications for the iOS app, called from Python via pyobjus:
//   autoclass('BANotifier').requestPermission()
//   autoclass('BANotifier').notifyWithTitle_body_(title, body)
// Appended to the generated main.m by ios/build.sh, so no Xcode project editing is needed.
#import <UserNotifications/UserNotifications.h>

@interface BANotifier : NSObject <UNUserNotificationCenterDelegate>
+ (void)requestPermission;
+ (void)notifyWithTitle:(NSString *)title body:(NSString *)body;
@end

@implementation BANotifier
static BANotifier *shared = nil;

+ (void)requestPermission {
    UNUserNotificationCenter *center = [UNUserNotificationCenter currentNotificationCenter];
    if (!shared) { shared = [BANotifier new]; center.delegate = shared; }
    [center requestAuthorizationWithOptions:(UNAuthorizationOptionAlert | UNAuthorizationOptionSound | UNAuthorizationOptionBadge)
                          completionHandler:^(BOOL granted, NSError *error) {}];
}

+ (void)notifyWithTitle:(NSString *)title body:(NSString *)body {
    UNMutableNotificationContent *content = [UNMutableNotificationContent new];
    content.title = title;
    content.body = body;
    content.sound = [UNNotificationSound defaultSound];
    UNNotificationRequest *request = [UNNotificationRequest requestWithIdentifier:[[NSUUID UUID] UUIDString]
                                                                          content:content
                                                                          trigger:nil];
    [[UNUserNotificationCenter currentNotificationCenter] addNotificationRequest:request withCompletionHandler:nil];
}

// Show the banner even while the app is open.
- (void)userNotificationCenter:(UNUserNotificationCenter *)center
       willPresentNotification:(UNNotification *)notification
         withCompletionHandler:(void (^)(UNNotificationPresentationOptions))completionHandler {
    completionHandler(UNNotificationPresentationOptionBanner | UNNotificationPresentationOptionSound | UNNotificationPresentationOptionList);
}
@end
